// V17P-W04 Authenticated Local IPC Server & Client (`v17p-ipc/1`)
// Supports NDJSON framing over stdio pipes OR 0600 Unix domain sockets,
// HMAC-SHA256 `ipc/handshake`, 1 MiB payload bound, request correlation,
// `deadline_ms`, `ipc/cancel`, `ipc/ping`, allowlist & Core-escalation rejection.

import crypto from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import {
  IPC_PROTOCOL_VERSION,
  MAX_DEADLINE_MS,
  MAX_PAYLOAD_BYTES,
  MIN_DEADLINE_MS,
  PluginContractError,
  REQUEST_ID_RE,
  computeHandshakeMac,
  decodeIpcFrame,
  encodeIpcFrame,
  sanitizeErrorMessage,
  verifyHandshakeMac,
} from '../contracts/index.mjs';

function extractSafeRequestId(rawBuf) {
  try {
    const parsed = JSON.parse(rawBuf.toString('utf8'));
    if (parsed && typeof parsed === 'object' && typeof parsed.id === 'string' && REQUEST_ID_RE.test(parsed.id)) {
      return parsed.id;
    }
  } catch {
    // Unparseable frame; use safe synthetic correlation id
  }
  return 'invalid-request';
}

function toContractError(err, fallbackCode = 'E_TRANSPORT_FAILURE') {
  if (err instanceof PluginContractError) return err;
  return new PluginContractError(fallbackCode, sanitizeErrorMessage(err?.message || String(err)));
}

export function attachLineFramedReader(readable, { onLine, onOversized, onClose, maxBytes = MAX_PAYLOAD_BYTES }) {
  let chunks = [];
  let bufferedBytes = 0;
  let droppingOversized = false;

  const flushLine = (lineBuf) => {
    if (lineBuf.byteLength === 0) return;
    if (lineBuf.byteLength > maxBytes) {
      onOversized(lineBuf.byteLength);
      return;
    }
    onLine(lineBuf);
  };

  const onData = (chunk) => {
    let data = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, 'utf8');
    let offset = 0;

    while (offset < data.byteLength) {
      const nlIdx = data.indexOf(0x0a, offset); // '\n'
      if (droppingOversized) {
        if (nlIdx === -1) {
          return;
        }
        droppingOversized = false;
        offset = nlIdx + 1;
        continue;
      }

      if (nlIdx === -1) {
        const slice = data.subarray(offset);
        if (bufferedBytes + slice.byteLength > maxBytes) {
          const actual = bufferedBytes + slice.byteLength;
          chunks = [];
          bufferedBytes = 0;
          droppingOversized = true;
          onOversized(actual);
          return;
        }
        chunks.push(slice);
        bufferedBytes += slice.byteLength;
        return;
      }

      const slice = data.subarray(offset, nlIdx);
      const totalLineBytes = bufferedBytes + slice.byteLength + 1; // include '\n'
      if (totalLineBytes > maxBytes) {
        chunks = [];
        bufferedBytes = 0;
        offset = nlIdx + 1;
        onOversized(totalLineBytes);
        continue;
      }

      const lineBuf = chunks.length === 0
        ? slice
        : Buffer.concat([...chunks, slice], bufferedBytes + slice.byteLength);
      chunks = [];
      bufferedBytes = 0;
      offset = nlIdx + 1;
      flushLine(lineBuf);
    }
  };

  const handleEnd = () => {
    if (!droppingOversized && bufferedBytes > 0) {
      const lineBuf = Buffer.concat(chunks, bufferedBytes);
      chunks = [];
      bufferedBytes = 0;
      flushLine(lineBuf);
    }
    if (typeof onClose === 'function') onClose();
  };

  readable.on('data', onData);
  readable.on('end', handleEnd);
  readable.on('close', handleEnd);

  return () => {
    readable.off('data', onData);
    readable.off('end', handleEnd);
    readable.off('close', handleEnd);
  };
}

export class IpcServerSession {
  constructor({
    input,
    output,
    writeFrame = null,
    sessionToken,
    handlers = {},
    maxClockSkewMs = 5 * 60 * 1000,
    onClose = null,
  }) {
    if (typeof sessionToken !== 'string' || sessionToken.length < 32) {
      throw new PluginContractError('E_AUTH_REQUIRED', 'IPC server requires sessionToken >= 32 characters');
    }
    this._input = input;
    this._output = output;
    this._writeFrameFn = writeFrame;
    this._sessionToken = sessionToken;
    this._handlers = handlers;
    this._maxClockSkewMs = maxClockSkewMs;
    this._onClose = onClose;

    this._authenticated = false;
    this._peerId = null;
    this._seenNonces = new Set();
    this._inflight = new Map();
    this._closed = false;

    this._detach = attachLineFramedReader(this._input, {
      maxBytes: MAX_PAYLOAD_BYTES,
      onLine: (lineBuf) => {
        void this._handleLine(lineBuf);
      },
      onOversized: (actualBytes) => {
        this._sendError(
          'oversized-frame',
          new PluginContractError(
            'E_TRANSPORT_FAILURE',
            `IPC frame exceeds max_payload_bytes (${MAX_PAYLOAD_BYTES})`,
            { details: { max_payload_bytes: MAX_PAYLOAD_BYTES, actual_bytes: actualBytes } },
          ),
        );
      },
      onClose: () => this.close(),
    });
  }

  get authenticated() {
    return this._authenticated;
  }

  get peerId() {
    return this._peerId;
  }

  _writeRaw(buf) {
    if (this._closed) return;
    try {
      if (typeof this._writeFrameFn === 'function') {
        this._writeFrameFn(buf);
      } else if (this._output && !this._output.destroyed && this._output.writable) {
        this._output.write(buf);
      }
    } catch {
      // Transport closed while writing
    }
  }

  _sendResult(id, result) {
    try {
      const frame = encodeIpcFrame({
        jsonrpc: '2.0',
        protocol_version: IPC_PROTOCOL_VERSION,
        id,
        result,
      });
      this._writeRaw(frame);
    } catch (err) {
      this._sendError(id, toContractError(err, 'E_TRANSPORT_FAILURE'));
    }
  }

  _sendError(id, contractErr) {
    const safeErr = toContractError(contractErr);
    try {
      const frame = encodeIpcFrame({
        jsonrpc: '2.0',
        protocol_version: IPC_PROTOCOL_VERSION,
        id: REQUEST_ID_RE.test(String(id)) ? String(id) : 'invalid-request',
        error: safeErr.toRpcError(),
      });
      this._writeRaw(frame);
    } catch {
      // Fallback should never be needed because toRpcError produces a valid canonical envelope
    }
  }

  async _handleLine(lineBuf) {
    if (this._closed) return;
    let req;
    try {
      req = decodeIpcFrame(lineBuf);
    } catch (err) {
      const reqId = extractSafeRequestId(lineBuf);
      this._sendError(reqId, toContractError(err, 'E_BAD_MANIFEST'));
      return;
    }

    if (!Object.hasOwn(req, 'method')) {
      this._sendError(req.id, new PluginContractError('E_BAD_MANIFEST', 'Server only accepts IPC requests'));
      return;
    }

    if (req.method === 'ipc/handshake') {
      try {
        verifyHandshakeMac(this._sessionToken, req.params.mac, {
          protocolVersion: req.protocol_version,
          peerId: req.params.peer_id,
          nonce: req.params.nonce,
          timestampMs: req.params.timestamp_ms,
        });
        if (this._seenNonces.has(req.params.nonce)) {
          throw new PluginContractError('E_AUTH_REQUIRED', 'Handshake nonce replay rejected', { path: '$.params.nonce' });
        }
        if (this._maxClockSkewMs > 0) {
          const skew = Math.abs(Date.now() - req.params.timestamp_ms);
          if (skew > this._maxClockSkewMs) {
            throw new PluginContractError('E_AUTH_EXPIRED', 'Handshake timestamp outside allowed clock skew window', { path: '$.params.timestamp_ms' });
          }
        }
        this._seenNonces.add(req.params.nonce);
        if (this._seenNonces.size > 1000) {
          const oldest = this._seenNonces.values().next().value;
          this._seenNonces.delete(oldest);
        }
        this._authenticated = true;
        this._peerId = req.params.peer_id;
        this._sendResult(req.id, {
          authenticated: true,
          protocol_version: IPC_PROTOCOL_VERSION,
          peer_id: this._peerId,
          server_time_ms: Date.now(),
        });
      } catch (err) {
        this._sendError(req.id, toContractError(err, 'E_AUTH_REQUIRED'));
      }
      return;
    }

    if (!this._authenticated) {
      this._sendError(
        req.id,
        new PluginContractError('E_AUTH_REQUIRED', 'Peer must complete authenticated ipc/handshake before invoking methods'),
      );
      return;
    }

    if (req.method === 'ipc/ping') {
      this._sendResult(req.id, {
        pong: true,
        peer_id: this._peerId,
        server_time_ms: Date.now(),
        echoed_sent_at_ms: req.params.sent_at_ms ?? null,
      });
      return;
    }

    if (req.method === 'ipc/cancel') {
      const targetId = req.params.target_request_id;
      const active = this._inflight.get(targetId);
      if (active) {
        active.cancelled = true;
        active.controller.abort();
        this._sendResult(req.id, { cancelled: true, target_request_id: targetId });
      } else {
        this._sendResult(req.id, { cancelled: false, target_request_id: targetId });
      }
      return;
    }

    const handler = this._handlers[req.method];
    if (typeof handler !== 'function') {
      this._sendError(
        req.id,
        new PluginContractError('E_UNSUPPORTED', `Handler for IPC method ${JSON.stringify(req.method)} is not implemented on this host`),
      );
      return;
    }

    if (this._inflight.has(req.id)) {
      this._sendError(req.id, new PluginContractError('E_BAD_MANIFEST', `Duplicate in-flight request id ${JSON.stringify(req.id)}`));
      return;
    }

    const controller = new AbortController();
    const state = { controller, cancelled: false, timedOut: false, timer: null };
    state.timer = setTimeout(() => {
      state.timedOut = true;
      controller.abort();
    }, req.deadline_ms);
    state.timer.unref?.();
    this._inflight.set(req.id, state);

    try {
      const result = await Promise.race([
        Promise.resolve().then(() =>
          handler(req.params, {
            requestId: req.id,
            method: req.method,
            deadlineMs: req.deadline_ms,
            signal: controller.signal,
            peerId: this._peerId,
          }),
        ),
        new Promise((_, reject) => {
          controller.signal.addEventListener('abort', () => {
            if (state.cancelled) {
              reject(new PluginContractError('E_CANCELLED', `Request ${req.id} cancelled`));
            } else {
              reject(new PluginContractError('E_DEADLINE', `Request ${req.id} exceeded deadline (${req.deadline_ms}ms)`));
            }
          }, { once: true });
        }),
      ]);
      this._sendResult(req.id, result ?? {});
    } catch (err) {
      this._sendError(req.id, toContractError(err, 'E_TRANSPORT_FAILURE'));
    } finally {
      clearTimeout(state.timer);
      this._inflight.delete(req.id);
    }
  }

  close() {
    if (this._closed) return;
    this._closed = true;
    this._detach?.();
    for (const state of this._inflight.values()) {
      clearTimeout(state.timer);
      state.cancelled = true;
      state.controller.abort();
    }
    this._inflight.clear();
    if (typeof this._onClose === 'function') {
      this._onClose();
    }
  }
}

export async function createUnixSocketIpcServer({
  socketPath,
  sessionToken,
  handlers = {},
  maxClockSkewMs = 5 * 60 * 1000,
}) {
  if (typeof socketPath !== 'string' || !socketPath.trim()) {
    throw new PluginContractError('E_BAD_MANIFEST', 'socketPath must be a non-empty string');
  }
  try {
    fs.unlinkSync(socketPath);
  } catch {
    // No stale socket
  }

  const sockets = new Set();
  const sessions = new Set();

  const server = net.createServer((socket) => {
    sockets.add(socket);
    const session = new IpcServerSession({
      input: socket,
      output: socket,
      sessionToken,
      handlers,
      maxClockSkewMs,
      onClose: () => {
        sessions.delete(session);
        sockets.delete(socket);
      },
    });
    sessions.add(session);
    socket.on('error', () => {
      session.close();
      socket.destroy();
    });
  });

  await new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(socketPath, () => {
      server.off('error', reject);
      try {
        fs.chmodSync(socketPath, 0o600);
        resolve();
      } catch (err) {
        server.close();
        reject(err);
      }
    });
  });

  return {
    socketPath,
    server,
    async close() {
      for (const session of sessions) session.close();
      for (const sock of sockets) sock.destroy();
      await new Promise((resolve) => server.close(() => resolve()));
      try {
        fs.unlinkSync(socketPath);
      } catch {
        // Already removed
      }
    },
  };
}

export class IpcClient {
  constructor({ input, output, onDisconnect = null }) {
    this._input = input;
    this._output = output;
    this._onDisconnect = onDisconnect;
    this._pending = new Map();
    this._rawWaiters = [];
    this._counter = 0;
    this._closed = false;

    this._detach = attachLineFramedReader(this._input, {
      maxBytes: MAX_PAYLOAD_BYTES,
      onLine: (lineBuf) => this._handleLine(lineBuf),
      onOversized: (actualBytes) => {
        this._rejectAll(
          new PluginContractError(
            'E_TRANSPORT_FAILURE',
            `Received oversized IPC frame (${actualBytes} bytes > ${MAX_PAYLOAD_BYTES})`,
          ),
        );
      },
      onClose: () => {
        this.close(new PluginContractError('E_TRANSPORT_FAILURE', 'IPC transport closed'));
      },
    });
  }

  static async connectUnixSocket(socketPath, { timeoutMs = 5000 } = {}) {
    const socket = net.createConnection({ path: socketPath });
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        socket.destroy();
        reject(new PluginContractError('E_DEADLINE', 'Timed out connecting to IPC Unix socket'));
      }, timeoutMs);
      socket.once('connect', () => {
        clearTimeout(timer);
        resolve();
      });
      socket.once('error', (err) => {
        clearTimeout(timer);
        reject(new PluginContractError('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err))));
      });
    });
    const client = new IpcClient({ input: socket, output: socket });
    client._socket = socket;
    socket.on('error', (err) => {
      client.close(new PluginContractError('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err))));
    });
    return client;
  }

  _handleLine(lineBuf) {
    if (this._rawWaiters.length > 0) {
      const waiter = this._rawWaiters.shift();
      clearTimeout(waiter.timer);
      waiter.resolve(lineBuf.toString('utf8'));
      return;
    }

    let msg;
    try {
      msg = decodeIpcFrame(lineBuf);
    } catch {
      return;
    }

    const pending = this._pending.get(msg.id);
    if (!pending) return;
    this._pending.delete(msg.id);
    clearTimeout(pending.timer);

    if (msg.error) {
      const code = msg.error.data?.error_code || 'E_TRANSPORT_FAILURE';
      pending.reject(
        new PluginContractError(code, msg.error.message, {
          path: msg.error.data?.path ?? null,
          details: msg.error.data?.details ?? null,
        }),
      );
    } else {
      pending.resolve(msg.result);
    }
  }

  _rejectAll(err) {
    for (const pending of this._pending.values()) {
      clearTimeout(pending.timer);
      pending.reject(err);
    }
    this._pending.clear();
    for (const waiter of this._rawWaiters.splice(0)) {
      clearTimeout(waiter.timer);
      waiter.reject(err);
    }
  }

  nextId(prefix = 'req') {
    this._counter += 1;
    return `${prefix}-${this._counter}-${crypto.randomBytes(4).toString('hex')}`;
  }

  async handshake({
    sessionToken,
    peerId = 'mimi-cordis-host',
    nonce = crypto.randomBytes(16).toString('hex'),
    timestampMs = Date.now(),
    deadlineMs = 5000,
  }) {
    const mac = computeHandshakeMac(sessionToken, {
      protocolVersion: IPC_PROTOCOL_VERSION,
      peerId,
      nonce,
      timestampMs,
    });
    return this.request(
      'ipc/handshake',
      {
        peer_id: peerId,
        nonce,
        timestamp_ms: timestampMs,
        mac,
      },
      { deadlineMs },
    );
  }

  request(method, params = {}, { deadlineMs = 15_000, id = null } = {}) {
    if (this._closed) {
      return Promise.reject(new PluginContractError('E_TRANSPORT_FAILURE', 'IPC client is closed'));
    }
    const clampedDeadline = Math.max(MIN_DEADLINE_MS, Math.min(Math.trunc(deadlineMs), MAX_DEADLINE_MS));
    const reqId = id ?? this.nextId();
    const frame = encodeIpcFrame({
      jsonrpc: '2.0',
      protocol_version: IPC_PROTOCOL_VERSION,
      id: reqId,
      method,
      deadline_ms: clampedDeadline,
      params,
    });

    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this._pending.delete(reqId);
        reject(new PluginContractError('E_DEADLINE', `IPC request ${method} (${reqId}) timed out after ${clampedDeadline}ms`));
      }, clampedDeadline + 500);
      timer.unref?.();

      this._pending.set(reqId, { resolve, reject, timer });
      try {
        this._output.write(frame);
      } catch (err) {
        clearTimeout(timer);
        this._pending.delete(reqId);
        reject(new PluginContractError('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err))));
      }
    });
  }

  sendRawFrameAndWait(rawLine, { timeoutMs = 3000 } = {}) {
    if (this._closed) {
      return Promise.reject(new PluginContractError('E_TRANSPORT_FAILURE', 'IPC client is closed'));
    }
    const buf = Buffer.isBuffer(rawLine) ? rawLine : Buffer.from(String(rawLine), 'utf8');
    const payload = buf.byteLength > 0 && buf[buf.byteLength - 1] === 0x0a
      ? buf
      : Buffer.concat([buf, Buffer.from('\n', 'utf8')]);

    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        const idx = this._rawWaiters.findIndex((w) => w.timer === timer);
        if (idx >= 0) this._rawWaiters.splice(idx, 1);
        reject(new PluginContractError('E_DEADLINE', 'Timed out waiting for raw IPC response'));
      }, timeoutMs);
      timer.unref?.();
      this._rawWaiters.push({ resolve, reject, timer });
      try {
        this._output.write(payload);
      } catch (err) {
        clearTimeout(timer);
        reject(new PluginContractError('E_TRANSPORT_FAILURE', sanitizeErrorMessage(err?.message || String(err))));
      }
    });
  }

  close(reason = null) {
    if (this._closed) return;
    this._closed = true;
    this._detach?.();
    const err = reason ?? new PluginContractError('E_TRANSPORT_FAILURE', 'IPC client closed');
    this._rejectAll(err);
    try {
      this._socket?.destroy();
    } catch {
      // Ignore
    }
    if (typeof this._onDisconnect === 'function') {
      this._onDisconnect(err);
    }
  }
}
