import Foundation
import JavaScriptCore

/// Pure computation bridge executing Mimi's GenUI v2 expression evaluator (`guEval`)
/// and D3 nice linear scale math inside Apple's native `JavaScriptCore` (`JSContext`),
/// sharing exact semantics with `frontend/web/shared/genui/{renderer,d3-scale-axis}.js`.
public enum GenUINativeIdentityState: String, Sendable, Equatable {
    case pending
    case verified
}

public struct GenUINiceScaleResult: Sendable, Equatable {
    public let domainMin: Double
    public let domainMax: Double
    public let step: Double
    public let ticks: [Double]
}

public struct GenUIMapMarker: Identifiable, Sendable, Equatable {
    public let id: String
    public let title: String
    public let lat: Double
    public let lng: Double
    public let kind: String
    public let time: String?
    public let eta: String?
    public let status: String?
}

public struct GenUIMapSpec: Sendable, Equatable {
    public let title: String
    public let centerLat: Double
    public let centerLng: Double
    public let zoom: Double
    public let markers: [GenUIMapMarker]
}

public struct GenUIActionCardSpec: Identifiable, Sendable, Equatable {
    public let id: String
    public let title: String
    public let subtitle: String?
    public let icon: String
    public let prompt: String
    public let cta: String
    public let isPrimary: Bool
}

public enum GenUIBridgeError: Error, LocalizedError, Equatable {
    case contextUnavailable
    case expressionRejected(String)
    case unverifiedIdentityBlocked

    public var errorDescription: String? {
        switch self {
        case .contextUnavailable:
            return "JavaScriptCore context unavailable"
        case .expressionRejected(let expr):
            return "GenUI expression rejected by sandbox: \(expr)"
        case .unverifiedIdentityBlocked:
            return "Interactive sendPrompt requires verified native_identity and message_id"
        }
    }
}

/// Thread-safe JSContext wrapper for GenUI v2 expression evaluation and D3 nice ticks.
public final class GenUICoreBridge {
    private let lock = NSLock()
    private let context: JSContext

    private static let embeddedCoreJS: String = #"""
    const FORBIDDEN = new Set(['__proto__', 'prototype', 'constructor']);
    const own = (o, k) => o != null && typeof o === 'object' && !FORBIDDEN.has(k) && Object.prototype.hasOwnProperty.call(o, k);
    const BASE_FN = {
      ceil: Math.ceil,
      floor: Math.floor,
      round: (x, d = 0) => Math.round(x * (10 ** d)) / (10 ** d),
      min: Math.min,
      max: Math.max,
      abs: Math.abs,
      sum: arr => Array.isArray(arr) ? arr.reduce((a, b) => a + (Number(b) || 0), 0) : (Number(arr) || 0),
      avg: arr => Array.isArray(arr) && arr.length ? arr.reduce((a, b) => a + (Number(b) || 0), 0) / arr.length : 0,
      len: v => (Array.isArray(v) || typeof v === 'string') ? v.length : 0,
      count: (arr, pred) => !Array.isArray(arr) ? 0 : (pred == null ? arr.length : arr.filter(x => _evalPred(x, pred)).length),
      filter: (arr, pred) => Array.isArray(arr) ? arr.filter(x => _evalPred(x, pred)) : [],
      pluck: (arr, key) => Array.isArray(arr) && typeof key === 'string' && !FORBIDDEN.has(key) ? arr.map(x => own(x, key) ? x[key] : undefined).filter(v => v !== undefined) : [],
      join: (arr, sep = ', ') => Array.isArray(arr) ? arr.join(String(sep)) : String(arr ?? ''),
      fmtNum: (n, d = 0) => Number.isFinite(Number(n)) ? Number(n).toFixed(Math.max(0, Math.min(6, Number(d) || 0))) : '0',
      pct: (num, den, d = 0) => { const dm = Number(den); if (!dm) return '0%'; const r = (Number(num) / dm) * 100; return `${d > 0 ? r.toFixed(Math.min(4, d)) : Math.round(r)}%`; },
      clamp: (v, lo, hi) => Math.max(Number(lo), Math.min(Number(hi), Number(v))),
      upper: s => String(s ?? '').toUpperCase(),
      lower: s => String(s ?? '').toLowerCase(),
      trim: s => String(s ?? '').trim(),
    };
    function _evalPred(item, expr) {
      if (item == null || typeof item !== 'object') return false;
      try { return Boolean(guEvalV2(String(expr), item)); } catch { return false; }
    }
    function guEvalV2(src, S) {
      if (typeof src !== 'string' || src.length > 256) throw new Error('expr_limit');
      const T = src.match(/\d+(?:\.\d+)?|[A-Za-z_][\w.]*|>=|<=|==|!=|&&|\|\||"[^"]*"|'[^']*'|[-+*/%()<>,!?:]/g) || [];
      if (T.length > 64 || T.join('').replace(/\s+/g, '') !== src.replace(/\s+/g, '') || !T.length) throw new Error('expr_syntax');
      let p = 0; const pk = () => T[p], nx = () => T[p++];
      const prim = () => {
        const t = nx(); if (t == null) throw new Error('eof');
        if (t === '(') { const v = tern(); if (nx() !== ')') throw new Error('paren'); return v; }
        if (/^\d/.test(t)) return +t;
        if (t[0] === '"' || t[0] === "'") return t.slice(1, -1);
        if (t === 'true' || t === 'false') return t === 'true';
        if (/^[A-Za-z_]/.test(t)) {
          if (pk() === '(') {
            nx(); if (!own(BASE_FN, t)) throw new Error('unknown_fn');
            const args = [];
            if (pk() !== ')') { args.push(tern()); while (pk() === ',') { nx(); args.push(tern()); } }
            if (nx() !== ')') throw new Error('call_close');
            return BASE_FN[t](...args);
          }
          const parts = t.split('.');
          if (parts.some(k => FORBIDDEN.has(k))) throw new Error('forbidden_key');
          const v = parts.reduce((o, k) => {
            if (o == null) return undefined;
            if (Array.isArray(o) && /^\d+$/.test(k)) return o[+k];
            return own(o, k) ? o[k] : undefined;
          }, S);
          if (v === undefined) throw new Error('undef');
          return v;
        }
        throw new Error('token');
      };
      const un = () => { if (pk() === '-') { nx(); return -un(); } if (pk() === '!') { nx(); return !un(); } return prim(); };
      const mul = () => { let v = un(); while (['*','/','%'].includes(pk())) { const o = nx(), r = un(); v = o === '*' ? v * r : o === '/' ? v / r : v % r; } return v; };
      const add = () => { let v = mul(); while (pk() === '+' || pk() === '-') { const o = nx(), r = mul(); v = o === '+' ? v + r : v - r; } return v; };
      const cmp = () => { let v = add(); while (['>','<','>=','<=','==','!='].includes(pk())) { const o = nx(), r = add(); v = o === '>' ? v > r : o === '<' ? v < r : o === '>=' ? v >= r : o === '<=' ? v <= r : o === '==' ? v == r : v != r; } return v; };
      const and = () => { let v = cmp(); while (pk() === '&&') { nx(); v = v && cmp(); } return v; };
      const or = () => { let v = and(); while (pk() === '||') { nx(); v = v || and(); } return v; };
      const tern = () => { const c = or(); if (pk() === '?') { nx(); const a = tern(); if (nx() !== ':') throw new Error('tern'); return c ? a : tern(); } return c; };
      const v = tern();
      if (p < T.length) throw new Error('trailing');
      if (typeof v === 'number' && !isFinite(v)) throw new Error('nan');
      if (v !== null && typeof v === 'object' && !Array.isArray(v)) throw new Error('obj');
      return Array.isArray(v) ? v.join(', ') : v;
    }
    function niceLinearScale(rawMin, rawMax, tickCount) {
      let d0 = Number.isFinite(rawMin) ? rawMin : 0;
      let d1 = Number.isFinite(rawMax) ? rawMax : 1;
      if (d0 === d1) { const pad = Math.abs(d0) > 0 ? Math.abs(d0) * 0.2 : 1; d0 = d0 >= 0 ? 0 : d0 - pad; d1 += pad; }
      if (d0 > d1) { const tmp = d0; d0 = d1; d1 = tmp; }
      const step0 = Math.abs(d1 - d0) / Math.max(2, tickCount || 5);
      let step = Math.pow(10, Math.floor(Math.log(step0) / Math.LN10));
      const err = step0 / step;
      if (err >= Math.sqrt(50)) step *= 10;
      else if (err >= Math.sqrt(10)) step *= 5;
      else if (err >= Math.sqrt(2)) step *= 2;
      const niceMin = Math.floor(d0 / step) * step;
      const niceMax = Math.ceil(d1 / step) * step;
      const ticks = [];
      for (let i = 0; i <= 32; i++) {
        const val = +(niceMin + i * step).toPrecision(12);
        if (val > niceMax + step * 1e-6) break;
        ticks.push(Object.is(val, -0) ? 0 : val);
      }
      return { domainMin: niceMin, domainMax: niceMax, step, ticks };
    }
    """#

    public init() throws {
        guard let ctx = JSContext() else {
            throw GenUIBridgeError.contextUnavailable
        }
        ctx.exceptionHandler = { _, _ in }
        ctx.evaluateScript(Self.embeddedCoreJS)
        self.context = ctx
    }

    public func evaluateExpression(_ expr: String, stateJSON: String = "{}") throws -> String {
        lock.lock()
        defer { lock.unlock() }
        context.exception = nil
        let script = "(function(expr, stateStr){ var S = JSON.parse(stateStr); return String(guEvalV2(expr, S)); })"
        guard let fn = context.evaluateScript(script),
              let result = fn.call(withArguments: [expr, stateJSON]),
              context.exception == nil,
              !result.isUndefined else {
            throw GenUIBridgeError.expressionRejected(expr)
        }
        return result.toString() ?? ""
    }

    public func computeNiceScale(min rawMin: Double, max rawMax: Double, tickCount: Int = 5) throws -> GenUINiceScaleResult {
        lock.lock()
        defer { lock.unlock() }
        context.exception = nil
        guard let fn = context.objectForKeyedSubscript("niceLinearScale"),
              let obj = fn.call(withArguments: [rawMin, rawMax, tickCount]),
              context.exception == nil,
              let dict = obj.toDictionary() else {
            throw GenUIBridgeError.contextUnavailable
        }
        let dMin = (dict["domainMin"] as? NSNumber)?.doubleValue ?? rawMin
        let dMax = (dict["domainMax"] as? NSNumber)?.doubleValue ?? rawMax
        let step = (dict["step"] as? NSNumber)?.doubleValue ?? 1.0
        let rawTicks = (dict["ticks"] as? [NSNumber]) ?? []
        return GenUINiceScaleResult(
            domainMin: dMin,
            domainMax: dMax,
            step: step,
            ticks: rawTicks.map { $0.doubleValue }
        )
    }

    /// Gate sendPrompt strictly on verified native identity + non-empty message_id (matches blocks.js:328).
    public static func dispatchVerifiedSendPrompt(
        prompt: String,
        nativeIdentity: GenUINativeIdentityState,
        messageId: String?,
        handler: (String) -> Void
    ) throws {
        guard nativeIdentity == .verified, let mid = messageId, !mid.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw GenUIBridgeError.unverifiedIdentityBlocked
        }
        handler(prompt)
    }
}
