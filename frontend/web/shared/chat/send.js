import {CHAT_BASE, ChatSession, chatError, terminalStatuses, sessionAPI} from './session.js';
import {parseSSE, sessionStream} from './stream.js';
import {isMimiUiEvent, translateMimiUiEvent} from './mimi-ui-events.js';

const STOP_SCOPES = new Set(['current_turn', 'worker', 'task_tree']);

function sleepRace(ms, extraPromise = null) {
  let timer = null;
  const timeout = new Promise(resolve => {
    timer = setTimeout(() => resolve('timeout'), ms);
  });
  if (!extraPromise) return timeout;
  return Promise.race([
    extraPromise.then(() => 'settled', () => 'settled'),
    timeout,
  ]).finally(() => {
    if (timer !== null) clearTimeout(timer);
  });
}

export function isConfirmedSteerReceipt(receipt, expectedRunId = null) {
  if (!receipt || typeof receipt !== 'object' || Array.isArray(receipt)) return false;
  if (receipt.queued === true || receipt.mode === 'queue' || receipt.status === 'queued') return false;
  if (expectedRunId && String(receipt.run_id || '') !== String(expectedRunId)) return false;
  return Boolean(
    receipt.accepted === true ||
    receipt.steered === true ||
    receipt.confirmed === true ||
    receipt.status === 'steered' ||
    receipt.status === 'accepted'
  );
}

export function runControlAPI(http) {
  const base = sessionAPI(http);
  return {
    ...base,
    stop: (id, run_id, body) =>
      http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/runs/${encodeURIComponent(run_id)}/stop`, {method: 'POST', body}),
    steer: (id, run_id, body) =>
      http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/runs/${encodeURIComponent(run_id)}/steer`, {method: 'POST', body}),
    queueList: id =>
      http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/queue`),
    queueAdd: (id, body) =>
      http(`${CHAT_BASE}/sessions/${encodeURIComponent(id)}/queue`, {method: 'POST', body}),
    queueRemove: async (id, queue_id, body = {}) => {
      const payload = {queue_id, ...body};
      try {
        return await http(
          `${CHAT_BASE}/sessions/${encodeURIComponent(id)}/queue?queue_id=${encodeURIComponent(queue_id)}`,
          {method: 'DELETE', body: payload},
        );
      } catch (error) {
        if ((error?.status === 404 || error?.status === 405) &&
            ['NOT_FOUND', 'METHOD_NOT_ALLOWED'].includes(error?.code)) {
          return http(
            `${CHAT_BASE}/sessions/${encodeURIComponent(id)}/queue/${encodeURIComponent(queue_id)}`,
            {method: 'DELETE', body: payload},
          );
        }
        throw error;
      }
    },
  };
}

export class ChatSender {
  constructor({
    http,
    fetch,
    emit = () => {},
    stopPollIntervalMs = 150,
    stopMaxPolls = 40,
    key = () => globalThis.crypto.randomUUID(),
  }) {
    this.api = runControlAPI(http);
    this.fetch = fetch;
    this.emit = emit;
    this.stopPollIntervalMs = stopPollIntervalMs;
    this.stopMaxPolls = stopMaxPolls;
    this.key = key;
    this.sessions = new Map();
    this.inflightRuns = new Map();
    this.inflightStops = new Map();
    this.stoppingRunIds = new Set();
    this.pendingTurnStops = new Map();
    this.steerCapabilities = new Map();
  }

  get(id) {
    if (!this.sessions.has(id)) this.sessions.set(id, new ChatSession(id));
    return this.sessions.get(id);
  }

  isStopping(sessionOrId) {
    const state = typeof sessionOrId === 'string' ? this.get(sessionOrId) : sessionOrId;
    if (!state) return false;
    if (state.status === 'stopping') return true;
    const originId = state.run_origin_session_id || state.origin_session_id || state.session_id;
    if (this.pendingTurnStops.has(originId)) return true;
    return Boolean(state.run_id && this.stoppingRunIds.has(state.run_id));
  }

  steerCapability(sessionOrId) {
    const state = typeof sessionOrId === 'string' ? this.get(sessionOrId) : sessionOrId;
    if (!state) return 'unknown';
    return (
      this.steerCapabilities.get(state.session_id) ||
      this.steerCapabilities.get(state.origin_session_id) ||
      'unknown'
    );
  }

  setSteerCapability(sessionOrId, capability) {
    const state = typeof sessionOrId === 'string' ? this.get(sessionOrId) : sessionOrId;
    if (!state || !['supported', 'unsupported', 'unknown'].includes(capability)) return;
    const prev = this.steerCapability(state);
    this.steerCapabilities.set(state.session_id, capability);
    if (state.origin_session_id) this.steerCapabilities.set(state.origin_session_id, capability);
    if (prev !== capability) {
      this.emit('chat:steer-capability', {
        session_id: state.session_id,
        origin_session_id: state.origin_session_id,
        capability,
      });
    }
  }

  _observeRunCapabilities(state, payload) {
    if (!payload || typeof payload !== 'object') return;
    if (typeof payload.steer_supported === 'boolean') {
      this.setSteerCapability(state, payload.steer_supported ? 'supported' : 'unsupported');
    } else if (Array.isArray(payload.capabilities)) {
      if (payload.capabilities.includes('steer') || payload.capabilities.includes('run_steer')) {
        this.setSteerCapability(state, 'supported');
      }
    }
  }

  publishIdentities(state) {
    for (const link of state.drainIdentities()) this.emit('chat:identity', link);
  }

  normalized(event, state, origin_session_id) {
    const p = event.payload || event.data;
    const mid = p.message_id ?? p.message?.id;
    const message = state.assistants.get(JSON.stringify([p.run_id, mid]));
    const payload = {
      ...p,
      native_message_id: message?.message_id ?? null,
      native_identity: message?.native_identity || 'pending',
      stream_message_id: message?.stream_message_id ?? mid ?? null,
      presentation_key: message?.presentation_key ?? null,
    };
    return {...event, data: payload, payload, origin_session_id};
  }

  async history(id) {
    const state = this.get(id);
    const result = await this.api.history(id);
    state.restore(result);
    this._observeRunCapabilities(state, result);
    this.sessions.set(state.session_id, state);
    this.publishIdentities(state);
    this.emit('chat:history', {
      session_id: state.session_id,
      origin_session_id: state.run_origin_session_id,
      messages: state.messages,
    });
    return state;
  }

  async recover(id) {
    const state = this.get(id);
    const lookupId = state.run_origin_session_id || state.origin_session_id || id;
    let run = null, error = null;
    try { if (state.run_id) run = await this.api.run(lookupId, state.run_id); } catch (e) { error = e; }
    try {
      state.restore(await this.api.history(lookupId), run);
    } catch (e) {
      error = e;
      if (run) state.restore({data: [], unavailable: true}, run);
    }
    if (run) this._observeRunCapabilities(state, run);
    if (!run && state.pending) state.status = 'unknown';
    if (state.run_id && this.stoppingRunIds.has(state.run_id) && !terminalStatuses.has(state.status) && state.status !== 'unknown') {
      state.status = 'stopping';
      state.pending = true;
    }
    if (terminalStatuses.has(state.status) && state.run_id) {
      this.stoppingRunIds.delete(state.run_id);
      if (run?.pending_steer) {
        this.emit('chat:pending-steer', {
          session_id: state.session_id,
          origin_session_id: lookupId,
          run_id: state.run_id,
          pending_steer: run.pending_steer,
        });
      }
    }
    if (error) state.error = error.message;
    if (state.status !== 'running' && state.status !== 'stopping') {
      state.activityProjector.settleAllRunning(
        terminalStatuses.has(state.status) ? state.status : 'unknown',
        {error: state.error},
      );
    }
    this.sessions.set(state.session_id, state);
    this.publishIdentities(state);
    this.emit('chat:history', {
      session_id: state.session_id,
      origin_session_id: state.run_origin_session_id,
      messages: state.messages,
    });
    this.emit('chat:recovered', {
      session_id: state.session_id,
      origin_session_id: state.run_origin_session_id,
      run_id: state.run_id,
      status: state.status,
      error: state.error,
    });
    return state;
  }

  async send({session_id, text, seat_id = null, expected_version, attachments = [], quote, group_id, group_expected_version, turn_context = null, signal}) {
    const state = this.get(session_id);
    if (state.pending) throw chatError('SESSION_BUSY', '该会话正在运行或上次提交结果未知，请先回读状态');
    if (!String(text || '').trim() && !attachments.length) throw chatError('EMPTY_MESSAGE', '请输入消息');
    state.run_origin_session_id = session_id;
    state.pending = true;
    state.status = 'submitting';
    state.draft = text;
    state.error = null;
    state.target = null;
    state.run_id = null;
    const body = {
      message: text,
      ...(group_id ? {group_id, group_expected_version} : {}),
      ...(seat_id ? {seat_id, expected_version} : {}),
      ...(attachments.length ? {attachments} : {}),
      ...(quote ? {quote} : {}),
      ...(turn_context ? {turn_context: structuredClone(turn_context)} : {}),
    };
    let accepted = false;
    const turnPromise = (async () => {
      try {
        const response = await sessionStream(
          `${CHAT_BASE}/sessions/${encodeURIComponent(session_id)}/chat/stream`,
          body,
          {fetch: this.fetch, signal},
        );
        for await (const rawEvent of parseSSE(response)) {
          let sessionEvents = [rawEvent];
          if (isMimiUiEvent(rawEvent)) {
            const translated = translateMimiUiEvent(rawEvent, {
              originSessionId: session_id,
              assistantContentForRun: (rid, mid) => state.assistants.get(JSON.stringify([rid, mid]))?.content,
            });
            sessionEvents = translated.sessionEvents;
            if (!sessionEvents.length && translated.canonical) {
              state.observeUiEvent(translated.canonical);
            }
            for (const side of translated.sideEvents) {
              this.emit(side.name, {...side.payload, origin_session_id: session_id});
            }
          }
          for (const event of sessionEvents) {
            if (!state.apply(event)) continue;
            this.sessions.set(state.session_id, state);
            const payload = event.payload || event.data || {};
            this._observeRunCapabilities(state, payload);
            if (event.name === 'run.stopping' && !terminalStatuses.has(state.status)) {
              state.status = 'stopping';
            } else if (event.name === 'run.steered') {
              this.setSteerCapability(state, 'supported');
            }
            if (state.run_id && this.stoppingRunIds.has(state.run_id) && !terminalStatuses.has(state.status)) {
              state.status = 'stopping';
            }
            if (event.name === 'run.started' && !accepted) {
              accepted = true;
              state.draft = '';
              this.emit('chat:accepted', {
                origin_session_id: session_id,
                session_id: state.session_id,
                run_id: state.run_id,
                target: state.target,
                text,
              });
            }
            const deferredStop = state.run_id ? this.pendingTurnStops.get(session_id) : null;
            if (deferredStop) {
              this.pendingTurnStops.delete(session_id);
              if (!terminalStatuses.has(state.status)) state.status = 'stopping';
              void this._executeRunStop(session_id, state.run_id, deferredStop)
                .then(deferredStop.resolve, deferredStop.reject);
            }
            if (terminalStatuses.has(state.status) && state.run_id) {
              this.stoppingRunIds.delete(state.run_id);
              if (payload.pending_steer) {
                this.emit('chat:pending-steer', {
                  session_id: state.session_id,
                  origin_session_id: session_id,
                  run_id: state.run_id,
                  pending_steer: payload.pending_steer,
                });
              }
            }
            this.publishIdentities(state);
            this.emit('chat:event', this.normalized(event, state, session_id));
          }
        }
        // Disconnecting SSE without a terminal frame NEVER counts as stopped;
        // mark unknown first and let authoritative recover() establish real state.
        if (!terminalStatuses.has(state.status)) {
          state.status = 'unknown';
          state.activityProjector.settleRunningAsUnknown(state.run_id);
        }
        await this.recover(session_id);
        return state;
      } catch (error) {
        // Only explicit HTTP rejections prove no chat was admitted. Network/parse/abort
        // errors may have occurred after submission and must never fake cancellation or replay.
        if (error.status >= 400 && error.status < 500) {
          state.pending = false;
          state.status = 'rejected';
          state.activityProjector.settleAllRunning('failed', {error: error.message});
        } else {
          state.status = 'unknown';
          state.activityProjector.settleAllRunning('unknown', {error: error.message});
          await this.recover(session_id);
        }
        state.error = error.message;
        const deferredStop = this.pendingTurnStops.get(session_id);
        if (deferredStop) {
          this.pendingTurnStops.delete(session_id);
          if (state.run_id && state.pending) {
            void this._executeRunStop(session_id, state.run_id, deferredStop)
              .then(deferredStop.resolve, deferredStop.reject);
          } else {
            deferredStop.resolve({
              run_id: state.run_id,
              session_id: state.session_id,
              scope: deferredStop.scope,
              request_key: deferredStop.request_key,
              status: state.status,
              terminal: terminalStatuses.has(state.status) || state.status === 'rejected',
              ...(state.error ? {error: state.error} : {}),
            });
          }
        }
        this.emit('chat:error', {
          origin_session_id: session_id,
          session_id: state.session_id,
          run_id: state.run_id,
          status: state.status,
          error,
        });
        throw error;
      } finally {
        const deferredStop = this.pendingTurnStops.get(session_id);
        if (deferredStop && !state.pending) {
          this.pendingTurnStops.delete(session_id);
          deferredStop.resolve({
            run_id: state.run_id,
            session_id: state.session_id,
            scope: deferredStop.scope,
            request_key: deferredStop.request_key,
            status: state.status,
            terminal: terminalStatuses.has(state.status),
          });
        }
        if (this.inflightRuns.get(session_id) === turnPromise) {
          this.inflightRuns.delete(session_id);
        }
      }
    })();
    this.inflightRuns.set(session_id, turnPromise);
    return turnPromise;
  }

  async stop({session_id, run_id = null, scope = 'current_turn', target_id = null, request_key = null} = {}) {
    if (!STOP_SCOPES.has(scope)) {
      throw chatError('INVALID_STOP_SCOPE', `Unsupported stop scope: ${scope}`);
    }
    if (scope === 'worker' && !String(target_id || '').trim()) {
      throw chatError('STOP_TARGET_REQUIRED', 'Stopping a worker requires target_id');
    }
    const state = this.get(session_id);
    const originId = state.run_origin_session_id || state.origin_session_id || session_id;
    const rid = run_id || state.run_id;

    if (!rid) {
      if (scope !== 'worker' && state.pending && state.status === 'submitting') {
        const existing = this.pendingTurnStops.get(originId);
        if (existing) return existing.promise;
        const reqKey = request_key || this.key();
        let resolve, reject;
        const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
        this.pendingTurnStops.set(originId, {scope, target_id, request_key: reqKey, promise, resolve, reject});
        state.status = 'stopping';
        this.emit('chat:stopping', {
          origin_session_id: originId,
          session_id: state.session_id,
          run_id: null,
          scope,
          request_key: reqKey,
          status: 'stopping',
        });
        return promise;
      }
      throw chatError('NO_ACTIVE_RUN', '当前没有正在运行的回复');
    }

    const knownRun = state.runs.get(rid);
    if (scope !== 'worker' && !state.pending && knownRun && terminalStatuses.has(knownRun.status)) {
      return {
        run_id: rid,
        session_id: state.session_id,
        scope,
        request_key: request_key || null,
        status: knownRun.status,
        terminal: true,
      };
    }

    const stopKey = JSON.stringify([originId, rid, scope, target_id || '']);
    if (this.inflightStops.has(stopKey)) {
      return this.inflightStops.get(stopKey).promise;
    }
    const reqKey = request_key || this.key();
    const promise = this._executeRunStop(originId, rid, {scope, target_id, request_key: reqKey})
      .finally(() => {
        if (this.inflightStops.get(stopKey)?.promise === promise) {
          this.inflightStops.delete(stopKey);
        }
      });
    this.inflightStops.set(stopKey, {request_key: reqKey, promise});
    return promise;
  }

  async _executeRunStop(originId, rid, {scope = 'current_turn', target_id = null, request_key}) {
    const state = this.get(originId);
    const body = {
      scope,
      ...(target_id ? {target_id} : {}),
      request_key,
    };

    if (scope === 'worker') {
      const receipt = await this.api.stop(originId, rid, body);
      const terminal = Boolean(receipt?.terminal === true || terminalStatuses.has(receipt?.status));
      const normalized = {
        ...receipt,
        run_id: receipt?.run_id || rid,
        session_id: receipt?.session_id || state.session_id,
        scope,
        target_id,
        request_key,
        terminal,
      };
      this.emit('chat:worker-stop', {
        origin_session_id: originId,
        session_id: state.session_id,
        run_id: rid,
        scope,
        target_id,
        request_key,
        receipt: normalized,
      });
      return normalized;
    }

    this.stoppingRunIds.add(rid);
    if ((!state.run_id || state.run_id === rid) && !terminalStatuses.has(state.status)) {
      state.status = 'stopping';
      state.pending = true;
    }
    this.emit('chat:stopping', {
      origin_session_id: originId,
      session_id: state.session_id,
      run_id: rid,
      scope,
      request_key,
      status: 'stopping',
    });

    const observedRunStatus = () => {
      const entryStatus = state.runs.get(rid)?.status;
      if (entryStatus && terminalStatuses.has(entryStatus)) return entryStatus;
      if (!state.run_id || state.run_id === rid) return state.status;
      return entryStatus || null;
    };

    const recoverTargetRun = async () => {
      if (!state.run_id || state.run_id === rid) {
        await this.recover(originId);
        return observedRunStatus();
      }
      const snap = await this.api.run(originId, rid);
      if (snap?.status) {
        state.runs.set(rid, {...(state.runs.get(rid) || {}), status: snap.status});
      }
      return snap?.status || observedRunStatus();
    };

    let stopResponse = null;
    try {
      stopResponse = await this.api.stop(originId, rid, body);
    } catch (error) {
      // Competitive completion vs stop (404/409): read back authoritative run status before failing.
      if (error?.status === 404 || error?.status === 409) {
        this.stoppingRunIds.delete(rid);
        const recoveredStatus = await recoverTargetRun();
        if (terminalStatuses.has(recoveredStatus)) {
          const settled = {
            run_id: rid,
            session_id: state.session_id,
            scope,
            request_key,
            status: recoveredStatus,
            terminal: true,
            ...(state.error ? {error: state.error} : {}),
          };
          this.emit('chat:stopped', {origin_session_id: originId, ...settled});
          return settled;
        }
      }
      this.stoppingRunIds.delete(rid);
      if (!state.run_id || state.run_id === rid) {
        state.status = 'unknown';
        state.error = error.message;
      }
      this.emit('chat:error', {
        origin_session_id: originId,
        session_id: state.session_id,
        run_id: rid,
        status: observedRunStatus() || 'unknown',
        error,
      });
      throw error;
    }

    let finalStatus = observedRunStatus();
    try {
      if (stopResponse?.status === 'unknown') {
        this.stoppingRunIds.delete(rid);
        finalStatus = await recoverTargetRun();
        if (!terminalStatuses.has(finalStatus)) {
          finalStatus = 'unknown';
          if (!state.run_id || state.run_id === rid) {
            state.status = 'unknown';
            state.pending = true;
            if (stopResponse.error) state.error = stopResponse.error;
          }
        }
      } else {
        if (stopResponse?.terminal === true || terminalStatuses.has(stopResponse?.status)) {
          finalStatus = await recoverTargetRun();
        }
        let polls = 0;
        while (!terminalStatuses.has(finalStatus) && finalStatus !== 'unknown' && polls < this.stopMaxPolls) {
          polls++;
          const inflight = (!state.run_id || state.run_id === rid)
            ? (this.inflightRuns.get(originId) || this.inflightRuns.get(state.session_id) || null)
            : null;
          await sleepRace(this.stopPollIntervalMs, inflight);
          finalStatus = observedRunStatus();
          if (terminalStatuses.has(finalStatus) || finalStatus === 'unknown') break;
          let runSnap = null;
          try {
            runSnap = await this.api.run(originId, rid);
          } catch (pollErr) {
            finalStatus = 'unknown';
            if (!state.run_id || state.run_id === rid) {
              state.error = pollErr.message;
              state.status = 'unknown';
              state.pending = true;
            }
            break;
          }
          if (terminalStatuses.has(runSnap?.status) || runSnap?.terminal === true) {
            this.stoppingRunIds.delete(rid);
            finalStatus = await recoverTargetRun();
            break;
          }
          if (runSnap?.status === 'unknown') {
            this.stoppingRunIds.delete(rid);
            finalStatus = 'unknown';
            if (!state.run_id || state.run_id === rid) {
              state.status = 'unknown';
              state.pending = true;
              if (runSnap.error) state.error = runSnap.error;
            }
            break;
          }
          finalStatus = 'stopping';
          if (!state.run_id || state.run_id === rid) {
            state.status = 'stopping';
            state.pending = true;
          }
        }
        if (!terminalStatuses.has(finalStatus) && finalStatus !== 'unknown') {
          // Never fabricate cancellation when authoritative terminal readback did not arrive.
          this.stoppingRunIds.delete(rid);
          finalStatus = 'unknown';
          if (!state.run_id || state.run_id === rid) {
            state.status = 'unknown';
            state.pending = true;
            state.error = state.error || 'Stop requested; terminal outcome not yet confirmed';
          }
        }
      }
    } finally {
      if (terminalStatuses.has(finalStatus) || finalStatus === 'unknown') {
        this.stoppingRunIds.delete(rid);
      }
    }

    const result = {
      run_id: rid,
      session_id: state.session_id,
      scope,
      request_key,
      status: finalStatus,
      terminal: terminalStatuses.has(finalStatus),
      ...(state.run_id === rid && state.error ? {error: state.error} : {}),
    };
    this.emit('chat:stopped', {origin_session_id: originId, ...result});
    return result;
  }

  async steer({session_id, run_id = null, text, attachments = [], quote = '', request_key = null, turn_context = null} = {}) {
    if (Array.isArray(attachments) && attachments.length > 0) {
      throw chatError('STEER_ATTACHMENTS_UNSUPPORTED', '运行中引导不支持直接附带文件，请改用排队或打断发送');
    }
    const cleanText = String(text || '').trim();
    if (!cleanText) {
      throw chatError('EMPTY_MESSAGE', '请输入引导内容');
    }
    const state = this.get(session_id);
    const originId = state.run_origin_session_id || state.origin_session_id || session_id;
    const rid = run_id || state.run_id;
    if (!state.pending || state.status !== 'running' || !rid || this.isStopping(state)) {
      throw chatError('RUN_NOT_ACCEPTING_STEER', '当前没有正在运行且可接收引导的回复');
    }
    const fullText = [String(quote || '').trim(), cleanText].filter(Boolean).join('\n\n');
    const reqKey = request_key || this.key();
    const steerBody = {
      text: fullText,
      request_key: reqKey,
      ...(turn_context ? {turn_context: structuredClone(turn_context)} : {}),
    };
    let receipt;
    try {
      receipt = await this.api.steer(originId, rid, steerBody);
    } catch (error) {
      if (
        error?.status === 501 ||
        error?.status === 404 ||
        error?.status === 405 ||
        ['STEER_UNSUPPORTED', 'FEATURE_UNAVAILABLE', 'NOT_FOUND', 'METHOD_NOT_ALLOWED'].includes(error?.code)
      ) {
        this.setSteerCapability(state, 'unsupported');
        throw chatError(
          'STEER_UNSUPPORTED',
          error.message || '当前运行环境不支持运行中引导（Steer）',
        );
      }
      throw error;
    }
    if (!isConfirmedSteerReceipt(receipt, rid)) {
      throw chatError('STEER_NOT_CONFIRMED', '后端未返回已确认的运行引导回执，未将引导伪装为排队');
    }
    this.setSteerCapability(state, 'supported');
    const confirmed = {
      ...receipt,
      run_id: rid,
      session_id: receipt.session_id || state.session_id,
      request_key: reqKey,
      text: fullText,
      confirmed: true,
    };
    this.emit('chat:steered', {
      origin_session_id: originId,
      session_id: state.session_id,
      run_id: rid,
      request_key: reqKey,
      text: fullText,
      receipt: confirmed,
    });
    return confirmed;
  }
}
