// UI26 host-mounted Payment Sandbox feature (MGRS E3/G12 isolated takeover & receipt hydration).
// Sensitive card fields (PAN, CVV, expiry, cardholder) stay strictly inside the isolated host modal
// and are NEVER written to GenUI state, chat history, localStorage, or model context.

import { language } from '../../shared/i18n.js';
import { renderCommercePaymentBlock, renderCardBrandBadgeHTML, esc } from '../../shared/genui/templates/commerce-payment.js';

export const SANDBOX_CARD_BRANDS = Object.freeze(['visa', 'mastercard', 'unionpay']);

const BRAND_META = Object.freeze({
  visa: Object.freeze({ id: 'visa', zh: 'Visa', en: 'Visa', hint: '4*** **** **** **** (16位)' }),
  mastercard: Object.freeze({ id: 'mastercard', zh: 'Mastercard', en: 'Mastercard', hint: '51-55 / 2221-2720 (16位)' }),
  unionpay: Object.freeze({ id: 'unionpay', zh: '银联 UnionPay', en: 'UnionPay', hint: '62** **** **** **** (16-19位)' }),
});

function luhnOk(digits) {
  if (!/^\d{13,19}$/.test(digits)) return false;
  let sum = 0;
  let dbl = false;
  for (let i = digits.length - 1; i >= 0; i--) {
    let n = Number(digits[i]);
    if (dbl) {
      n *= 2;
      if (n > 9) n -= 9;
    }
    sum += n;
    dbl = !dbl;
  }
  return sum % 10 === 0;
}

export function validateSandboxCardInput({ card_brand, card_number, expiry, cvv, cardholder } = {}) {
  const brand = String(card_brand || '').trim().toLowerCase();
  if (!SANDBOX_CARD_BRANDS.includes(brand)) {
    return { valid: false, code: 'UNSUPPORTED_CARD_BRAND', messageZh: '请选择有效的沙盒卡品牌（Visa / Mastercard / 银联）', messageEn: 'Select a supported sandbox card brand (Visa / Mastercard / UnionPay).' };
  }
  const digits = String(card_number || '').replace(/[\s-]+/g, '');
  if (!/^\d{16,19}$/.test(digits) || !luhnOk(digits)) {
    return { valid: false, code: 'INVALID_CARD_NUMBER', messageZh: '沙盒卡号格式或 Luhn 校验未通过', messageEn: 'Invalid sandbox card number or Luhn check failed.' };
  }
  let prefixOk = false;
  if (brand === 'visa') prefixOk = digits.length === 16 && digits.startsWith('4');
  else if (brand === 'mastercard') {
    const p2 = Number(digits.slice(0, 2));
    const p4 = Number(digits.slice(0, 4));
    prefixOk = digits.length === 16 && ((p2 >= 51 && p2 <= 55) || (p4 >= 2221 && p4 <= 2720));
  } else if (brand === 'unionpay') {
    prefixOk = digits.length >= 16 && digits.length <= 19 && digits.startsWith('62');
  }
  if (!prefixOk) {
    return { valid: false, code: 'INVALID_CARD_NUMBER', messageZh: '卡号前缀或长度与所选卡品牌不匹配', messageEn: 'Card number prefix or length does not match the selected brand.' };
  }
  const expMatch = String(expiry || '').match(/^\s*(0[1-9]|1[0-2])\s*\/\s*(\d{2})\s*$/);
  if (!expMatch) {
    return { valid: false, code: 'INVALID_CARD_EXPIRY', messageZh: '请输入有效有效期（MM/YY）', messageEn: 'Enter a valid expiry date (MM/YY).' };
  }
  const expMonth = Number(expMatch[1]);
  const expYear = 2000 + Number(expMatch[2]);
  const now = new Date();
  const curYear = now.getUTCFullYear();
  const curMonth = now.getUTCMonth() + 1;
  if (expYear < curYear || (expYear === curYear && expMonth < curMonth)) {
    return { valid: false, code: 'INVALID_CARD_EXPIRY', messageZh: '卡片已过期', messageEn: 'Card is expired.' };
  }
  if (!/^\d{3,4}$/.test(String(cvv || '').trim())) {
    return { valid: false, code: 'INVALID_CVV', messageZh: '请输入 3 到 4 位安全码（CVV）', messageEn: 'Enter a 3 or 4 digit CVV.' };
  }
  const holder = String(cardholder || '').trim();
  if (!holder || holder.length > 128) {
    return { valid: false, code: 'INVALID_CARDHOLDER', messageZh: '请输入持卡人姓名', messageEn: 'Enter cardholder name.' };
  }
  return { valid: true, brand };
}

function clearModalInputs(container) {
  if (!container?.querySelectorAll) return;
  for (const inp of container.querySelectorAll('input')) {
    inp.value = '';
    inp.removeAttribute?.('value');
  }
}

function replaceCardInDom(doc, targetEl, renderedHtml) {
  if (!targetEl || !renderedHtml) return null;
  const hostWrap = targetEl.closest?.('.gu-commerce-wrap');
  const tmp = doc.createElement('div');
  tmp.innerHTML = renderedHtml;
  const parsedWrap = tmp.firstElementChild;
  if (!parsedWrap) return null;

  if (hostWrap && typeof hostWrap.replaceWith === 'function') {
    hostWrap.replaceWith(parsedWrap);
    return parsedWrap;
  }
  const nextCard = parsedWrap.querySelector?.('[data-commerce-tag]') || parsedWrap;
  if (typeof targetEl.replaceWith === 'function') {
    targetEl.replaceWith(nextCard);
    return nextCard;
  }
  return null;
}

export function mountPaymentSandbox(options = {}) {
  const doc = options.doc || options.root?.ownerDocument || globalThis.document;
  const root = options.root || doc?.body || doc;
  const http = options.http;
  const on = typeof options.on === 'function' ? options.on : null;
  const emit = typeof options.emit === 'function' ? options.emit : null;

  if (!doc || !root) {
    return { dispose() {}, openTakeoverModal() {}, hydrateOrder: async () => null, hydrateAll: async () => [] };
  }

  let disposed = false;
  let activeModal = null;
  let activeTriggerEl = null;
  const inflightOrders = new Set();
  const idempotencyKeys = new Map();
  // Private WeakSet of blocks returned directly by the authenticated same-origin host API.
  const hostFetchedBlocks = new WeakSet();

  function registerHostBlock(block) {
    if (!block || typeof block !== 'object') return null;
    const copy = { ...block };
    hostFetchedBlocks.add(copy);
    return copy;
  }

  function makeRenderDeps(hostOrders = undefined) {
    const deps = {
      trustedHandoff: true,
      ...(hostOrders ? { hostOrders } : {}),
    };
    if (typeof options.secretKey === 'string' && options.secretKey) {
      deps.secretKey = options.secretKey;
    } else if (typeof options.verifySignature === 'function') {
      deps.verifySignature = options.verifySignature;
    } else {
      deps.verifySignature = block => Boolean(
        block &&
        hostFetchedBlocks.has(block) &&
        typeof block.host_signature === 'string' &&
        /^[0-9a-f]{64}$/i.test(block.host_signature),
      );
    }
    return deps;
  }

  function getIdempotencyKey(orderId, takeoverNonce) {
    const cacheKey = `${orderId}:${takeoverNonce}`;
    let key = idempotencyKeys.get(cacheKey);
    if (!key) {
      key = `sbx-${orderId}-${String(takeoverNonce || 'nonce').slice(0, 24)}`;
      idempotencyKeys.set(cacheKey, key);
    }
    return key;
  }

  function closeModal() {
    if (!activeModal) return;
    clearModalInputs(activeModal);
    activeModal.remove?.();
    activeModal = null;
    activeTriggerEl = null;
  }

  function updateBrandSelectionUi(modal, brand) {
    modal.setAttribute('data-selected-brand', brand);
    for (const btn of modal.querySelectorAll('[data-brand-option]')) {
      const b = btn.getAttribute('data-brand-option');
      const selected = b === brand;
      btn.setAttribute('aria-pressed', selected ? 'true' : 'false');
      if (selected) btn.classList?.add('is-selected');
      else btn.classList?.remove('is-selected');
    }
    const hintEl = modal.querySelector?.('[data-brand-hint]');
    if (hintEl && BRAND_META[brand]) {
      hintEl.textContent = BRAND_META[brand].hint;
    }
  }

  function openTakeoverModal(info = {}) {
    if (disposed) return null;
    closeModal();
    const en = language(doc) === 'en';
    const orderId = String(info.orderId || info.order_ref || '').trim();
    const takeoverNonce = String(info.takeoverNonce || info.takeover_nonce || '').trim();
    const merchantName = String(info.merchantName || info.merchant_name || '');
    const amountDisplay = String(info.amountDisplay || info.amount_display || '');
    const initialBrand = SANDBOX_CARD_BRANDS.includes(String(info.cardBrand || '').toLowerCase())
      ? String(info.cardBrand).toLowerCase()
      : 'visa';
    const supportedBrands = Array.isArray(info.supportedBrands) && info.supportedBrands.length
      ? info.supportedBrands.filter(b => SANDBOX_CARD_BRANDS.includes(b))
      : [...SANDBOX_CARD_BRANDS];

    const modal = doc.createElement('section');
    modal.className = 'gu-payment-sandbox-modal';
    modal.setAttribute('role', 'dialog');
    modal.setAttribute('aria-modal', 'true');
    modal.setAttribute('data-payment-sandbox-modal', 'true');
    modal.setAttribute('data-sensitive-input-isolated', 'true');
    modal.setAttribute('data-pause-agent-observation', 'true');
    modal.setAttribute('data-order-ref', orderId);
    modal.setAttribute('data-takeover-nonce', takeoverNonce);
    modal.setAttribute('data-selected-brand', initialBrand);

    const brandButtonsHtml = supportedBrands.map(b => {
      const meta = BRAND_META[b];
      const label = en ? meta.en : meta.zh;
      const pressed = b === initialBrand ? 'true' : 'false';
      const badgeHtml = renderCardBrandBadgeHTML(b, { compact: true, en });
      return `<button type="button" class="gu-btn gu-ps-brand-btn${b === initialBrand ? ' is-selected' : ''}" data-brand-option="${esc(b)}" aria-pressed="${pressed}">${badgeHtml}<span class="gu-ps-brand-name">${esc(label)}</span></button>`;
    }).join('');

    modal.innerHTML =
      `<div class="gu-ps-dialog">` +
      `<header class="gu-ps-head"><div><b>${en ? 'Sandbox User Takeover' : '沙盒支付 · 本人隔离填写'}</b>` +
      `<small>${esc([merchantName, amountDisplay].filter(Boolean).join(' · '))}</small></div>` +
      `<button type="button" class="gu-btn gu-ps-close" data-payment-sandbox-close="true" aria-label="${en ? 'Close' : '关闭'}">×</button></header>` +
      `<div class="gu-ps-brands" role="group" aria-label="${en ? 'Sandbox card brand' : '选择沙盒卡品牌'}">${brandButtonsHtml}</div>` +
      `<p class="gu-text" data-brand-hint="true">${esc(BRAND_META[initialBrand].hint)}</p>` +
      `<form class="gu-ps-form" data-payment-sandbox-form="true" autocomplete="off">` +
      `<label>${en ? 'Card Number' : '沙盒卡号'}<input name="card_number" type="text" inputmode="numeric" autocomplete="off" data-sensitive-field="pan" required></label>` +
      `<div class="gu-ps-row">` +
      `<label>${en ? 'Expiry (MM/YY)' : '有效期 (MM/YY)'}<input name="expiry" type="text" placeholder="MM/YY" autocomplete="off" data-sensitive-field="expiry" required></label>` +
      `<label>${en ? 'CVV' : '安全码 (CVV)'}<input name="cvv" type="password" inputmode="numeric" autocomplete="off" data-sensitive-field="cvv" required></label>` +
      `</div>` +
      `<label>${en ? 'Cardholder' : '持卡人姓名'}<input name="cardholder" type="text" autocomplete="off" data-sensitive-field="cardholder" required></label>` +
      `<div class="gu-err" role="alert" data-payment-sandbox-error="true" hidden></div>` +
      `<div class="gu-acts"><button type="submit" class="gu-btn gu-btn-primary" data-payment-sandbox-submit="true">${en ? 'Authorize & Pay (Sandbox)' : '本人确认并完成沙盒支付'}</button>` +
      `<button type="button" class="gu-btn" data-payment-sandbox-close="true">${en ? 'Cancel' : '取消'}</button></div></form>` +
      `</div>`;

    const mountTarget = doc.body || root;
    mountTarget.append(modal);
    activeModal = modal;
    activeTriggerEl = info.triggerCardEl || null;

    const form = modal.querySelector('[data-payment-sandbox-form="true"]');
    const errEl = modal.querySelector('[data-payment-sandbox-error="true"]');

    const setErr = msg => {
      if (!errEl) return;
      errEl.textContent = msg || '';
      errEl.hidden = !msg;
    };

    modal.addEventListener('click', async event => {
      const target = event?.target;
      if (!target) return;
      if (target === modal) {
        closeModal();
        return;
      }
      const closeBtn = target.closest?.('[data-payment-sandbox-close="true"]');
      if (closeBtn) {
        closeModal();
        return;
      }
      const brandBtn = target.closest?.('[data-brand-option]');
      if (brandBtn) {
        const chosen = brandBtn.getAttribute('data-brand-option');
        if (SANDBOX_CARD_BRANDS.includes(chosen)) {
          updateBrandSelectionUi(modal, chosen);
          setErr('');
          if (typeof http === 'function' && orderId) {
            try {
              await http(`/api/features/payment_sandbox/orders/${encodeURIComponent(orderId)}/select-method`, {
                method: 'POST',
                body: { card_brand: chosen },
              });
            } catch {
              // Brand selection will also be submitted authoritatively on form submit.
            }
          }
        }
      }
    });

    form?.addEventListener('submit', async event => {
      event.preventDefault?.();
      if (disposed || !orderId || inflightOrders.has(orderId)) return;

      const selectedBrand = modal.getAttribute('data-selected-brand') || 'visa';
      const panInput = form.querySelector('input[name="card_number"]');
      const expInput = form.querySelector('input[name="expiry"]');
      const cvvInput = form.querySelector('input[name="cvv"]');
      const holderInput = form.querySelector('input[name="cardholder"]');

      let cardNumber = String(panInput?.value || '');
      let expiry = String(expInput?.value || '');
      let cvv = String(cvvInput?.value || '');
      let cardholder = String(holderInput?.value || '');

      const check = validateSandboxCardInput({
        card_brand: selectedBrand,
        card_number: cardNumber,
        expiry,
        cvv,
        cardholder,
      });
      if (!check.valid) {
        setErr(en ? check.messageEn : check.messageZh);
        return;
      }

      // Immediately clear sensitive card input fields in DOM before dispatching network call.
      clearModalInputs(modal);
      setErr('');

      if (typeof http !== 'function') {
        cardNumber = '';
        expiry = '';
        cvv = '';
        cardholder = '';
        setErr(en ? 'Payment host transport unavailable' : '支付宿主通道未连接');
        return;
      }

      const idemKey = getIdempotencyKey(orderId, takeoverNonce);
      inflightOrders.add(orderId);
      try {
        const res = await http(`/api/features/payment_sandbox/orders/${encodeURIComponent(orderId)}/submit`, {
          method: 'POST',
          body: {
            takeover_nonce: takeoverNonce,
            card_brand: check.brand,
            card_number: cardNumber,
            expiry,
            cvv,
            cardholder,
            idempotency_key: idemKey,
          },
        });
        const cardTarget = activeTriggerEl;
        if (res?.genui_block) {
          const trustedBlock = registerHostBlock(res.genui_block);
          const rendered = renderCommercePaymentBlock(
            trustedBlock,
            makeRenderDeps({ [orderId]: { ...res, payment_receipt: trustedBlock } }),
          );
          if (rendered.valid && cardTarget) {
            replaceCardInDom(doc, cardTarget, rendered.html);
          }
        }
        closeModal();
        emit?.('payment_sandbox:succeeded', {
          order_ref: orderId,
          receipt_id: res?.receipt_id || null,
          effect_id: res?.effect_id || null,
          card_brand: res?.card_brand || check.brand,
          payment_method_last4: res?.payment_method_last4 || null,
          status: res?.status || 'SUCCEEDED',
          charge_count: res?.charge_count ?? 1,
          deduplicated: Boolean(res?.deduplicated),
        });
      } catch (error) {
        setErr(error?.message || (en ? 'Sandbox payment failed. Please check details.' : '沙盒支付未成功，请检查填写信息后重试。'));
      } finally {
        cardNumber = '';
        expiry = '';
        cvv = '';
        cardholder = '';
        inflightOrders.delete(orderId);
      }
    });

    return modal;
  }

  async function hydrateOrder(orderId, targetEl) {
    if (disposed || typeof http !== 'function' || !orderId) return null;
    const readback = await http(`/api/features/payment_sandbox/orders/${encodeURIComponent(orderId)}`);
    if (disposed || !readback) return readback;
    if (readback.genui_block) {
      const trustedBlock = registerHostBlock(readback.genui_block);
      const hostReadback = readback.status === 'SUCCEEDED'
        ? { ...readback, payment_receipt: trustedBlock }
        : readback;
      const rendered = renderCommercePaymentBlock(
        trustedBlock,
        makeRenderDeps({ [orderId]: hostReadback }),
      );
      if (rendered.valid && targetEl) {
        replaceCardInDom(doc, targetEl, rendered.html);
      }
    }
    return readback;
  }

  async function hydrateAll() {
    if (disposed || !root?.querySelectorAll) return [];
    const cards = [...root.querySelectorAll('[data-commerce-tag="UserTakeoverGate"][data-order-ref], [data-commerce-tag="PaymentUnknownReconcile"][data-order-ref]')];
    const results = [];
    for (const card of cards) {
      const oid = card.getAttribute('data-order-ref');
      if (oid) results.push(await hydrateOrder(oid, card));
    }
    return results;
  }

  async function handleRootClick(event) {
    if (disposed) return;
    const target = event?.target;
    if (!target) return;

    const takeoverBtn = target.closest?.('[data-host-takeover-confirm="true"]');
    if (takeoverBtn) {
      const cardEl = takeoverBtn.closest?.('[data-commerce-tag="UserTakeoverGate"]') || takeoverBtn;
      const orderId = takeoverBtn.getAttribute('data-order-ref') || cardEl.getAttribute?.('data-order-ref') || '';
      const takeoverNonce = takeoverBtn.getAttribute('data-takeover-nonce') || cardEl.getAttribute?.('data-takeover-nonce') || '';
      const merchantName = takeoverBtn.getAttribute('data-merchant-name') || '';
      const amountDisplay = takeoverBtn.getAttribute('data-amount-display') || '';
      const cardBrand = takeoverBtn.getAttribute('data-card-brand') || cardEl.getAttribute?.('data-card-brand') || 'visa';
      const brandsAttr = takeoverBtn.getAttribute('data-supported-brands') || cardEl.getAttribute?.('data-supported-brands') || '';
      const supportedBrands = brandsAttr ? brandsAttr.split(',').map(s => s.trim()).filter(Boolean) : [...SANDBOX_CARD_BRANDS];
      openTakeoverModal({
        orderId,
        takeoverNonce,
        merchantName,
        amountDisplay,
        cardBrand,
        supportedBrands,
        triggerCardEl: cardEl,
      });
      return;
    }

    const reconcileBtn = target.closest?.('[data-host-reconcile="true"]');
    if (reconcileBtn && typeof http === 'function') {
      const cardEl = reconcileBtn.closest?.('[data-commerce-tag="PaymentUnknownReconcile"]') || reconcileBtn;
      const orderId = reconcileBtn.getAttribute('data-order-ref') || cardEl.getAttribute?.('data-order-ref') || '';
      if (!orderId || inflightOrders.has(orderId)) return;
      inflightOrders.add(orderId);
      try {
        const res = await http(`/api/features/payment_sandbox/orders/${encodeURIComponent(orderId)}/reconcile`, {
          method: 'POST',
          body: {},
        });
        if (res?.genui_block) {
          const trustedBlock = registerHostBlock(res.genui_block);
          const rendered = renderCommercePaymentBlock(
            trustedBlock,
            makeRenderDeps({ [orderId]: { ...res, payment_receipt: trustedBlock } }),
          );
          if (rendered.valid && cardEl) {
            replaceCardInDom(doc, cardEl, rendered.html);
          }
        }
      } finally {
        inflightOrders.delete(orderId);
      }
    }
  }

  root.addEventListener?.('click', handleRootClick);
  const offHydrate = on ? on('payment_sandbox:hydrate', payload => {
    if (disposed) return;
    if (payload?.orderId) {
      const card = root.querySelector?.(`[data-order-ref="${payload.orderId}"]`) || null;
      void hydrateOrder(payload.orderId, card);
    } else {
      void hydrateAll();
    }
  }) : null;

  return {
    openTakeoverModal,
    hydrateOrder,
    hydrateAll,
    dispose() {
      disposed = true;
      closeModal();
      root.removeEventListener?.('click', handleRootClick);
      if (typeof offHydrate === 'function') offHydrate();
    },
  };
}

export function attachPaymentSandboxHandlers(options = {}) {
  return mountPaymentSandbox(options);
}
