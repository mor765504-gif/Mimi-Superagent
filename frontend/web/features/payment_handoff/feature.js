const PAYMENT = '/api/features/payment_handoff';
const AUTH = '/api/features/auth_handoff';
const PENDING = 'RETURNED_PENDING_MERCHANT_READBACK';
const TERMINAL = new Set(['CONFIRMED_PAID', 'MERCHANT_FAILED', 'CANCELLED', 'EXPIRED']);
const CALLBACK_STATES = new Set([
  'DISPATCHED_TO_DEVICE', 'DEVICE_LAUNCHED', 'LOCAL_CASHIER_OR_QR', 'FALLBACK_MANUAL_TAKEOVER',
]);
const NATIVE_EVENTS = [
  'payment_handoff_state', 'payment_handoff_return', 'mimi:payment-handoff', 'mimi:payment-handoff-return',
];

// QR Model 2, error correction level L. Tables checked against Project Nayuki's
// QR Code generator. The payload is encoded exactly as supplied by the host.
const QR_ECC = [
  0, 7, 10, 15, 20, 26, 18, 20, 24, 30, 18, 20, 24, 26, 30, 22, 24, 28, 30, 28,
  28, 28, 28, 30, 30, 26, 28, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30, 30,
];
const QR_BLOCKS = [
  0, 1, 1, 1, 1, 1, 2, 2, 2, 2, 4, 4, 4, 4, 4, 6, 6, 6, 6, 7,
  8, 8, 9, 9, 10, 12, 12, 12, 13, 14, 15, 16, 17, 18, 19, 19, 20, 21, 22, 24, 25,
];

function qrMultiply(a, b) {
  let product = 0;
  while (b) {
    if (b & 1) product ^= a;
    a = (a << 1) ^ (a & 128 ? 0x11d : 0);
    b >>>= 1;
  }
  return product;
}

function qrCodewords(data, rawWords, version) {
  const blockCount = QR_BLOCKS[version];
  const eccLength = QR_ECC[version];
  let polynomial = [1];
  for (let root = 1; polynomial.length <= eccLength; root = qrMultiply(root, 2)) {
    const next = [1, ...polynomial.slice(1), 0];
    polynomial.forEach((coefficient, i) => { next[i + 1] ^= qrMultiply(coefficient, root); });
    polynomial = next;
  }
  const shortLength = Math.floor(rawWords / blockCount) - eccLength;
  const shortCount = blockCount - rawWords % blockCount;
  const blocks = [];
  let offset = 0;
  for (let index = 0; index < blockCount; index++) {
    const length = shortLength + Number(index >= shortCount);
    const bytes = data.slice(offset, offset + length);
    offset += length;
    const division = [...bytes, ...Array(eccLength).fill(0)];
    for (let i = 0; i < length; i++) {
      const factor = division[i];
      for (let j = 1; j <= eccLength; j++) division[i + j] ^= qrMultiply(factor, polynomial[j]);
    }
    blocks.push({ bytes, ecc: division.slice(length) });
  }
  const words = [];
  for (let i = 0; i <= shortLength; i++) {
    for (const block of blocks) if (i < block.bytes.length) words.push(block.bytes[i]);
  }
  for (let i = 0; i < eccLength; i++) for (const block of blocks) words.push(block.ecc[i]);
  return words;
}

export function encodeMerchantQR(payload) {
  if (typeof payload !== 'string' || !payload || payload.length > 2953) return null;
  const bytes = new TextEncoder().encode(payload);
  const utf8 = bytes.some(value => value >= 128);
  const headerBits = version => 4 + (version < 10 ? 8 : 16) + (utf8 ? 12 : 0);
  let version = 1;
  let capacity;
  let rawWords;
  for (; version <= 40; version++) {
    const alignCount = Math.floor(version / 7) + 2;
    let modules = (16 * version + 128) * version + 64;
    if (version >= 2) modules -= (25 * alignCount - 10) * alignCount - 55;
    if (version >= 7) modules -= 36;
    rawWords = Math.floor(modules / 8);
    capacity = 8 * (rawWords - QR_ECC[version] * QR_BLOCKS[version]);
    if (headerBits(version) + bytes.length * 8 <= capacity) break;
  }
  if (version > 40) return null;
  const bits = [];
  const append = (value, length) => {
    for (let i = length - 1; i >= 0; i--) bits.push((value >>> i) & 1);
  };
  if (utf8) { append(7, 4); append(26, 8); } // UTF-8 ECI
  append(4, 4);
  append(bytes.length, version < 10 ? 8 : 16);
  for (const byte of bytes) append(byte, 8);
  append(0, Math.min(4, capacity - bits.length));
  while (bits.length % 8) bits.push(0);
  const data = [];
  for (let i = 0; i < bits.length; i += 8) {
    data.push(bits.slice(i, i + 8).reduce((byte, bit) => (byte << 1) | bit, 0));
  }
  for (let pad = 0xec; data.length * 8 < capacity; pad ^= 0xfd) data.push(pad);
  const words = qrCodewords(data, rawWords, version);

  const size = 17 + version * 4;
  const matrix = Array.from({ length: size }, () => Array(size).fill(null));
  const set = (x, y, bit) => { matrix[y][x] = bit; };
  for (let i = 0; i < size; i++) {
    set(6, i, i % 2 === 0);
    set(i, 6, i % 2 === 0);
  }
  for (const [x, y] of [[3, 3], [size - 4, 3], [3, size - 4]]) {
    for (let dy = -4; dy <= 4; dy++) {
      for (let dx = -4; dx <= 4; dx++) {
        const distance = Math.max(Math.abs(dx), Math.abs(dy));
        if (matrix[y + dy]?.[x + dx] !== undefined) set(x + dx, y + dy, distance !== 2 && distance !== 4);
      }
    }
  }
  if (version > 1) {
    const count = Math.floor(version / 7) + 2;
    const step = version === 32 ? 26 : Math.ceil((size - 13) / (2 * (count - 1))) * 2;
    const positions = [6, ...Array.from({ length: count - 1 }, (_, i) => size - 7 - (count - 2 - i) * step)];
    const last = positions.at(-1);
    for (const y of positions) {
      for (const x of positions) {
        if ((x === 6 && (y === 6 || y === last)) || (x === last && y === 6)) continue;
        for (let dy = -2; dy <= 2; dy++) {
          for (let dx = -2; dx <= 2; dx++) set(x + dx, y + dy, Math.max(Math.abs(dx), Math.abs(dy)) !== 1);
        }
      }
    }
  }
  // Format BCH bits for level L and mask 0.
  const format = 0x77c4;
  const formatBit = i => Boolean((format >>> i) & 1);
  for (let i = 0; i < 6; i++) set(8, i, formatBit(i));
  set(8, 7, formatBit(6));
  set(8, 8, formatBit(7));
  set(7, 8, formatBit(8));
  for (let i = 9; i < 15; i++) set(14 - i, 8, formatBit(i));
  for (let i = 0; i < 8; i++) set(size - 1 - i, 8, formatBit(i));
  for (let i = 8; i < 15; i++) set(8, size - 15 + i, formatBit(i));
  set(8, size - 8, true);
  if (version >= 7) {
    let remainder = version;
    for (let i = 0; i < 12; i++) remainder = (remainder << 1) ^ ((remainder >>> 11) * 0x1f25);
    const code = (version << 12) | remainder;
    for (let i = 0; i < 18; i++) {
      const a = size - 11 + i % 3;
      const b = Math.floor(i / 3);
      set(a, b, Boolean((code >>> i) & 1));
      set(b, a, Boolean((code >>> i) & 1));
    }
  }
  let bitIndex = 0;
  let upward = true;
  for (let right = size - 1; right > 0; right -= 2) {
    if (right === 6) right--;
    for (let row = 0; row < size; row++) {
      const y = upward ? size - 1 - row : row;
      for (let x = right; x >= right - 1; x--) {
        if (matrix[y][x] !== null) continue;
        const bit = (words[bitIndex >>> 3] >>> (7 - bitIndex % 8)) & 1;
        set(x, y, Boolean(bit) !== ((x + y) % 2 === 0));
        bitIndex++;
      }
    }
    upward = !upward;
  }
  return matrix;
}

function renderQR(doc, payload, label) {
  const matrix = encodeMerchantQR(payload);
  if (!matrix) return null;
  const namespace = 'http://www.w3.org/2000/svg';
  const svg = doc.createElementNS(namespace, 'svg');
  const edge = matrix.length + 8;
  svg.setAttribute('viewBox', `0 0 ${edge} ${edge}`);
  svg.setAttribute('width', edge > 90 ? '280' : '224');
  svg.setAttribute('style', 'max-width: 100%; height: auto');
  svg.setAttribute('shape-rendering', 'crispEdges');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', label);
  const white = doc.createElementNS(namespace, 'path');
  white.setAttribute('fill', '#fff');
  white.setAttribute('d', `M0 0h${edge}v${edge}H0z`);
  const dark = doc.createElementNS(namespace, 'path');
  dark.setAttribute('fill', '#000');
  const modules = [];
  matrix.forEach((row, y) => row.forEach((bit, x) => {
    if (bit) modules.push(`M${x + 4} ${y + 4}h1v1h-1z`);
  }));
  dark.setAttribute('d', modules.join(''));
  svg.append(white, dark);
  return svg;
}

function cashierURL(raw) {
  try {
    const url = new URL(raw);
    if (url.protocol === 'https:' && !url.username && !url.password) return url.href;
  } catch { /* No verified HTTPS cashier is available. */ }
  return null;
}

function callbackBinding(row) {
  return {
    order_id: row.order_id,
    nonce: row.nonce,
    auth_context_hash: row.auth_context_hash,
    paired_device_id: row.paired_device_id,
  };
}

export function mountPaymentHandoff({ root, doc = root.ownerDocument, http, on, notify = () => {} }) {
  const win = doc.defaultView;
  const rows = new Map();
  const cards = new Map();
  const busy = new Set();
  const returnHints = new Set();
  const errors = new Map();
  const panel = doc.createElement('section');
  panel.hidden = true;
  panel.dataset.paymentHandoffs = '';
  const thread = root.querySelector('#thread');
  if (thread) thread.before(panel);
  else root.append(panel);
  const tr = (zh, en) => doc.documentElement.lang.startsWith('en') ? en : zh;
  let disposed = false;
  let refreshId = 0;
  let revision = 0;
  let pendingNativeLaunch = null;

  function render(row) {
    const id = row.handoff_id;
    let card = cards.get(id);
    if (!card && TERMINAL.has(row.status)) return;
    if (!card) {
      card = doc.createElement('article');
      card.className = 'gu-lac-card gu-lac-takeover';
      card.dataset.paymentHandoffId = id;
      card.tabIndex = -1;
      panel.append(card);
      cards.set(id, card);
      panel.hidden = false;
    }
    const focused = card.contains(doc.activeElement) ? doc.activeElement.dataset.handoffAction : null;
    const make = (tag, value) => {
      const el = doc.createElement(tag);
      el.textContent = value;
      return el;
    };
    const auth = row.handoff_kind === 'auth';
    const paid = row.status === 'CONFIRMED_PAID' && row.paid === true;
    const verified = row.status === 'CONFIRMED_PAID' && row.auth_verified === true;
    const statuses = {
      AWAITING_USER_APPROVAL: tr('等待确认', 'Awaiting approval'),
      DISPATCHED_TO_DEVICE: tr('等待设备接管', 'Waiting for device'),
      DEVICE_LAUNCHED: tr('等待应用处理', 'Waiting for app'),
      LOCAL_CASHIER_OR_QR: tr('等待收银台处理', 'Waiting for cashier'),
      FALLBACK_MANUAL_TAKEOVER: tr('等待手动接管', 'Waiting for manual takeover'),
      [PENDING]: tr('已返回，等待商户核验', 'Returned · awaiting merchant verification'),
      RECONCILIATION_UNKNOWN: tr('商户结果待核验', 'Merchant result unverified'),
      MERCHANT_FAILED: tr('商户报告处理失败', 'Merchant reported failure'),
      CANCELLED: tr('接力已取消', 'Handoff cancelled'),
      EXPIRED: tr('接力已过期', 'Handoff expired'),
    };
    const heading = make('strong', row.merchant_name || (auth ? tr('身份验证', 'Authentication') : tr('支付接力', 'Payment handoff')));
    let amount = null;
    if (!auth) {
      const formatter = new Intl.NumberFormat(doc.documentElement.lang || undefined, {
        style: 'currency', currency: row.currency,
      });
      amount = formatter.format(row.amount_minor / 10 ** formatter.resolvedOptions().maximumFractionDigits);
    }
    const order = make('p', [row.order_id, amount, row.channel || row.auth_type, row.paired_device_id].filter(Boolean).join(' · '));
    const status = make('p', paid ? tr('商户确认已付款', 'Merchant confirmed payment')
      : verified ? tr('身份已验证', 'Authentication verified')
        : statuses[returnHints.has(id) && CALLBACK_STATES.has(row.status) ? PENDING : row.status]
          || tr('等待核验', 'Awaiting verification'));
    status.setAttribute('role', 'status');
    const buttons = doc.createElement('footer');
    buttons.className = 'gu-lac-foot';
    const button = (action, label) => {
      const el = make('button', label);
      el.type = 'button';
      el.className = 'gu-lac-btn';
      el.dataset.handoffAction = action;
      el.disabled = busy.has(id);
      buttons.append(el);
    };
    const showCashier = ['LOCAL_CASHIER_OR_QR', 'FALLBACK_MANUAL_TAKEOVER'].includes(row.status);
    const extra = [];
    if (showCashier) {
      const qr = renderQR(doc, row.raw_merchant_qr_payload, tr('商户二维码', 'Merchant QR code'));
      if (qr) extra.push(qr);
      const href = cashierURL(row.original_cashier_url || row.target_url);
      if (href) {
        const link = make('a', auth ? tr('打开官方验证页', 'Open verified authentication page') : tr('打开官方收银台', 'Open merchant cashier'));
        link.href = href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
        link.className = 'gu-lac-link';
        extra.push(link);
      }
    }
    if (row.status === 'AWAITING_USER_APPROVAL' && !row.user_approved_at) {
      button('approve', tr('本人确认', 'Approve'));
    }
    if (row.user_approved_at && ['AWAITING_USER_APPROVAL', 'FALLBACK_MANUAL_TAKEOVER'].includes(row.status)) {
      button('dispatch', tr('在已配对设备上继续', 'Continue on paired device'));
      button('dispatch-local', tr('使用收银台或二维码', 'Use cashier or QR'));
    }
    if (CALLBACK_STATES.has(row.status) && row.user_approved_at && !row.nonce_spent && row.nonce) {
      button('callback', tr('我已完成操作，核对结果', 'I’ve returned · verify result'));
    }
    if (row.requires_merchant_readback || [PENDING, 'RECONCILIATION_UNKNOWN'].includes(row.status)) {
      button('readback', tr('核对商户结果', 'Check merchant status'));
    }
    if (['DISPATCHED_TO_DEVICE', 'DEVICE_LAUNCHED'].includes(row.status)) {
      button('fallback', tr('改用手动接管', 'Switch to manual takeover'));
    }
    if (row.status === 'FALLBACK_MANUAL_TAKEOVER' && row.user_approved_at) {
      button('reconnect', tr('手动操作已完成', 'Manual takeover completed'));
    }
    if (!TERMINAL.has(row.status)) button('cancel', tr('取消接力', 'Cancel handoff'));
    const error = errors.get(id);
    if (error) {
      const message = make('p', error);
      message.setAttribute('role', 'status');
      extra.push(message);
    }
    card.replaceChildren(heading, order, status, ...extra, buttons);
    if (focused) (buttons.querySelector(`[data-handoff-action="${focused}"]`) || card).focus();
  }

  function remember(row) {
    if (disposed || typeof row?.handoff_id !== 'string' || !['payment', 'auth'].includes(row.handoff_kind)) return;
    rows.set(row.handoff_id, row);
    if (!CALLBACK_STATES.has(row.status)) returnHints.delete(row.handoff_id);
    render(row);
  }

  async function restore() {
    const ticket = ++refreshId;
    const atRevision = revision;
    const result = await http(`${PAYMENT}/sessions`);
    if (disposed || ticket !== refreshId || revision !== atRevision) return;
    for (const row of result.sessions || []) if (!busy.has(row.handoff_id)) remember(row);
  }

  function launchNative(row) {
    const host = win.__mimiHost;
    if (typeof host?.paymentHandoff === 'function' && !pendingNativeLaunch && row.nonce) {
      pendingNativeLaunch = row.handoff_id;
      try {
        host.paymentHandoff({
          ...callbackBinding(row),
          handoff_id: row.handoff_id,
          merchant_origin: row.merchant_origin,
          handoff_kind: row.handoff_kind,
          channel: row.channel,
          auth_type: row.auth_type,
          target_url: row.app_launch_url || row.target_url,
          fallback_cashier_url: row.original_cashier_url || row.target_url,
          raw_merchant_qr_payload: row.raw_merchant_qr_payload,
          user_approved: true,
        });
      } catch (error) {
        pendingNativeLaunch = null;
        throw error;
      }
    } else if (host?.platform === 'macos-wkwebview') {
      win.webkit?.messageHandlers?.mimiHost?.postMessage({
        op: 'payment_handoff_to_phone', handoff_id: row.handoff_id, paired_device_id: row.paired_device_id,
      });
    }
  }

  async function action(row, name, eventBody) {
    const id = row.handoff_id;
    if (disposed || busy.has(id) || !rows.has(id)) return;
    const prefix = row.handoff_kind === 'auth' ? AUTH : PAYMENT;
    const post = (op, body = {}) => http(`${prefix}/${op}`, {
      method: 'POST', body: { ...body, handoff_id: id },
    });
    busy.add(id);
    revision++;
    errors.delete(id);
    render(row);
    try {
      if (name === 'dispatch' || name === 'dispatch-local') {
        const next = await post('dispatch', {
          paired_device_id: row.paired_device_id, prefer_local_cashier_or_qr: name === 'dispatch-local',
        });
        remember(next);
        if (!disposed && next.status === 'DISPATCHED_TO_DEVICE') launchNative(next);
      } else if (name === 'callback' || name === 'reconnect') {
        const body = name === 'callback' ? eventBody || callbackBinding(row) : {
          actor: 'user', paired_device_id: row.paired_device_id, manual_takeover_completed: true,
        };
        const returned = await post(name, body);
        if (returned.status !== PENDING) throw new Error('Expected merchant readback to be pending');
        remember(returned);
        // App return can only put the order into pending state. A separate
        // merchant readback is the only normal path from here to a receipt.
        if (!disposed) remember(await post('readback'));
      } else {
        remember(await post(name, name === 'approve' || name === 'cancel' ? { actor: 'user' } : {}));
      }
    } catch (error) {
      if (!disposed) errors.set(id, error?.status === 428
        ? tr('商户结果尚未核验。稍后重试。', 'Merchant result is unverified. Try again later.')
        : tr('暂时无法更新接力。请刷新状态后重试。', 'Could not update handoff. Refresh its status before retrying.'));
    } finally {
      busy.delete(id);
      revision++;
      if (!disposed) render(rows.get(id));
    }
  }

  async function native(kind, detail) {
    if (!detail || disposed) return;
    const returned = ['payment_handoff_return', 'mimi:payment-handoff-return'].includes(kind) || detail.state === PENDING;
    const id = detail.handoff_id || (!returned && kind === 'mimi:payment-handoff' ? pendingNativeLaunch : null);
    if (!returned && id === pendingNativeLaunch) pendingNativeLaunch = null;
    if (!id) return restore();
    if (returned || !rows.has(id)) await restore();
    const row = rows.get(id);
    if (!row || disposed) return;
    if (returned && CALLBACK_STATES.has(row.status)) {
      const binding = callbackBinding(row);
      if (row.nonce && !row.nonce_spent && Object.keys(binding).every(key => binding[key] && detail[key] === binding[key])) {
        await action(row, 'callback', { ...binding, ...(detail.callback_url ? { callback_url: detail.callback_url } : {}) });
      } else {
        returnHints.add(id);
        render(row);
      }
    } else if (!returned && detail.state === 'FALLBACK_MANUAL_TAKEOVER' && row.status === 'DISPATCHED_TO_DEVICE') {
      await action(row, 'fallback');
    } else if (!returned) {
      await restore();
    }
  }

  const lacActions = new Set([
    'request_transaction_approval', 'select_payment_channel', 'open_payment_handoff',
    'reconcile_payment', 'open_auth_handoff', 'reconnect_handoff', 'cancel_handoff', 'select_device',
  ]);
  async function review(button) {
    await restore();
    if (disposed) return;
    const source = button.closest('section[data-lac-tag]');
    const order = button.dataset.orderRef || source?.dataset.orderRef;
    const id = button.dataset.handoffId || source?.dataset.handoffId;
    const tag = button.dataset.lacTag || source?.dataset.lacTag;
    const op = button.dataset.lacAction;
    const matches = [...rows.values()].filter(row => {
      if (TERMINAL.has(row.status) || (id && row.handoff_id !== id) || (order && row.order_id !== order)) return false;
      if (tag === 'AuthenticationHandoff' && row.handoff_kind !== 'auth') return false;
      if (tag === 'PaymentHandoff' && row.handoff_kind !== 'payment') return false;
      if (op === 'select_device') return row.paired_device_id === button.dataset.itemId;
      if (op === 'select_payment_channel') return Boolean(id || order) && row.channel === button.dataset.itemId;
      return Boolean(id || order);
    });
    if (matches.length !== 1) {
      notify(tr('找不到匹配的已验证接力。', 'No matching verified handoff was found.'));
      return;
    }
    const [row] = matches;
    // Cards generated in chat can contain arbitrary order labels and amounts.
    // User approval and device dispatch are only available on the host readback card.
    cards.get(row.handoff_id)?.focus();
    if (op === 'reconcile_payment' && row.requires_merchant_readback) await action(row, 'readback');
  }

  const refresh = () => { void restore().catch(() => {}); };
  const reportReviewError = () => { if (!disposed) notify(tr('无法读取接力状态。', 'Could not load handoff status.')); };
  function click(event) {
    if (event.isTrusted !== true) return;
    const control = event.target?.closest?.('button[data-handoff-action]');
    if (control && panel.contains(control)) {
      const id = control.closest('[data-payment-handoff-id]')?.dataset.paymentHandoffId;
      const row = rows.get(id);
      if (row && !control.disabled) void action(row, control.dataset.handoffAction);
      return;
    }
    const lac = event.target?.closest?.('button[data-lac-action]');
    if (lac && root.contains(lac) && lacActions.has(lac.dataset.lacAction)) {
      event.preventDefault();
      void review(lac).catch(reportReviewError);
      return;
    }
    const authLink = event.target?.closest?.('a');
    if (!authLink?.closest('section[data-lac-tag="AuthenticationHandoff"]') || !root.contains(authLink)) return;
    const href = cashierURL(authLink.href);
    if (!href) return;
    const matches = [...rows.values()].filter(row => row.handoff_kind === 'auth' && !TERMINAL.has(row.status)
      && [row.target_url, row.original_cashier_url].some(url => cashierURL(url) === href));
    if (matches.length === 1) {
      event.preventDefault();
      cards.get(matches[0].handoff_id)?.focus();
    }
  }
  const previousDispatch = win.__mimiNativeDispatch;
  const deliver = (kind, detail) => { void native(kind, detail).catch(reportReviewError); };
  function dispatch(kind, payload) {
    if (NATIVE_EVENTS.includes(kind)) { deliver(kind, payload); return true; }
    return previousDispatch?.call(this, kind, payload);
  }
  win.__mimiNativeDispatch = dispatch;
  const listeners = NATIVE_EVENTS.map(kind => [kind, event => deliver(kind, event.detail)]);
  for (const [kind, listener] of listeners) win.addEventListener(kind, listener);
  root.addEventListener('click', click);
  win.addEventListener('online', refresh);
  const offAuth = on?.('auth:restored', refresh);
  refresh();

  return {
    dispose() {
      disposed = true;
      offAuth?.();
      win.removeEventListener('online', refresh);
      for (const [kind, listener] of listeners) win.removeEventListener(kind, listener);
      if (win.__mimiNativeDispatch === dispatch) win.__mimiNativeDispatch = previousDispatch;
      root.removeEventListener('click', click);
      panel.remove();
      cards.clear();
      rows.clear();
    },
    restore,
  };
}
