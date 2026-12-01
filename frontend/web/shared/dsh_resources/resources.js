// Ported from @deepseek-ai/dsh-client-resources (MIT License, Copyright (c) 2026 DeepSeek)
// Pinned upstream commit: 841f76d3c51966375ebed9b25512ebce4ac02079

export const RESOURCE_SCHEME = 'mimi-resource';
export const COMPAT_RESOURCE_SCHEMES = new Set(['mimi-resource', 'dsh-resource']);

export function createSnapshotStore(initialValue) {
  let snapshot = initialValue;
  const listeners = new Set();
  return {
    getSnapshot: () => snapshot,
    set(next) {
      if (Object.is(snapshot, next)) return;
      snapshot = next;
      for (const listener of [...listeners]) {
        try { listener(snapshot); } catch {}
      }
    },
    update(updater) {
      this.set(updater(snapshot));
    },
    subscribe(listener) {
      if (typeof listener !== 'function') return () => {};
      listeners.add(listener);
      return () => { listeners.delete(listener); };
    },
  };
}

export function protocolOf(address) {
  if (typeof address !== 'string' || !address.trim()) return undefined;
  try {
    const parsed = new URL(address);
    const scheme = parsed.protocol.replace(/:$/, '').toLowerCase();
    if (!COMPAT_RESOURCE_SCHEMES.has(scheme)) return undefined;
    return parsed.hostname === '' ? undefined : parsed.hostname.toLowerCase();
  } catch {
    return undefined;
  }
}

function idleSnapshot(status) {
  return { status, value: undefined, failure: undefined };
}

export class ResourceRegistry {
  constructor() {
    this.providers = new Map();
    this.records = new Map();
  }

  register(provider) {
    if (!provider || typeof provider.protocol !== 'string' || typeof provider.open !== 'function') {
      throw new Error('resources: invalid provider');
    }
    const { protocol } = provider;
    if (this.providers.has(protocol)) {
      throw new Error(`resources: protocol "${protocol}" already has a provider`);
    }
    this.providers.set(protocol, provider);
    for (const record of this.recordsOf(protocol)) {
      this.attach(record);
    }
    let active = true;
    return () => {
      if (!active) return;
      active = false;
      this.providers.delete(protocol);
      for (const record of this.recordsOf(protocol)) {
        this.detach(record);
      }
    };
  }

  pin(address, signal) {
    if (signal?.aborted) return () => {};
    const record = this.record(address);
    this.hold(record);
    let released = false;
    const releaseOnce = () => {
      if (released) return;
      released = true;
      this.release(record);
    };
    signal?.addEventListener?.('abort', releaseOnce, { once: true });
    return releaseOnce;
  }

  source(address) {
    return this.record(address).source;
  }

  /** Push an updated value or version bump to active subscribers of `address`. */
  notify(address, frame) {
    const record = this.records.get(address);
    if (!record) return false;
    if (frame && frame.ok === false) {
      record.store.set({
        status: 'failed',
        value: record.store.getSnapshot().value,
        failure: frame.error || { code: 'resource_error', message: 'Resource failed' },
      });
    } else {
      const value = frame && Object.prototype.hasOwnProperty.call(frame, 'value') ? frame.value : frame;
      record.store.set({ status: 'live', value, failure: undefined });
    }
    return true;
  }

  /** Restart active stream for `address` (used on manual reload). */
  reload(address) {
    const record = this.records.get(address);
    if (!record || record.holders <= 0) return;
    this.stop(record);
    this.start(record);
  }

  record(address) {
    let rec = this.records.get(address);
    if (rec === undefined) {
      rec = this.create(address);
      this.records.set(address, rec);
    }
    return rec;
  }

  create(address) {
    const protocol = protocolOf(address);
    const store = createSnapshotStore(idleSnapshot(this.providerOf(protocol) === undefined ? 'none' : 'loading'));
    const rec = {
      address,
      protocol,
      store,
      holders: 0,
      controller: undefined,
      source: {
        getSnapshot: () => store.getSnapshot(),
        subscribe: (listener) => {
          const unsubscribe = store.subscribe(listener);
          this.hold(rec);
          let active = true;
          return () => {
            if (!active) return;
            active = false;
            unsubscribe();
            this.release(rec);
          };
        },
      },
    };
    return rec;
  }

  providerOf(protocol) {
    return protocol === undefined ? undefined : this.providers.get(protocol);
  }

  *recordsOf(protocol) {
    for (const rec of this.records.values()) {
      if (rec.protocol === protocol) yield rec;
    }
  }

  hold(rec) {
    rec.holders += 1;
    if (rec.holders === 1) this.start(rec);
  }

  release(rec) {
    rec.holders = Math.max(0, rec.holders - 1);
    if (rec.holders > 0) return;
    this.stop(rec);
    rec.store.set(idleSnapshot(this.providerOf(rec.protocol) === undefined ? 'none' : 'loading'));
  }

  attach(rec) {
    if (rec.holders > 0) {
      this.start(rec);
      return;
    }
    rec.store.set(idleSnapshot('loading'));
  }

  detach(rec) {
    this.stop(rec);
    rec.store.set(idleSnapshot('none'));
  }

  start(rec) {
    const provider = this.providerOf(rec.protocol);
    if (provider === undefined) return;
    const controller = new AbortController();
    rec.controller = controller;
    if (rec.store.getSnapshot().status !== 'loading') {
      rec.store.set(idleSnapshot('loading'));
    }
    void this.consume(rec, provider, controller.signal);
  }

  stop(rec) {
    rec.controller?.abort();
    rec.controller = undefined;
  }

  async consume(rec, provider, signal) {
    try {
      const stream = provider.open(rec.address, { signal });
      for await (const frame of stream) {
        if (signal.aborted) break;
        rec.store.set(
          frame?.ok
            ? { status: 'live', value: frame.value, failure: undefined }
            : { status: 'failed', value: rec.store.getSnapshot().value, failure: frame?.error },
        );
      }
    } catch (err) {
      if (!signal.aborted) {
        rec.store.set({
          status: 'failed',
          value: rec.store.getSnapshot().value,
          failure: { code: err?.code || 'resource_stream_error', message: err?.message || 'Resource failed' },
        });
      }
    }
  }

  dispose() {
    for (const rec of this.records.values()) {
      this.stop(rec);
      rec.holders = 0;
    }
    this.records.clear();
    this.providers.clear();
  }
}
