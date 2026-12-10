// Settings > Local Vault. The host mounts this panel inside the Settings surface.
import { language } from '../../shared/i18n.js';

const BASE = '/api/features/vault';
const brands = {
  visa: 'Visa', mastercard: 'Mastercard', amex: 'American Express',
  discover: 'Discover', jcb: 'JCB', unionpay: 'UnionPay', diners: 'Diners Club', maestro: 'Maestro',
};

export function mountLocalVaultPanel(ctx, container, options = {}) {
  const doc = container.ownerDocument;
  const say = (zh, en) => language(doc) === 'en' ? en : zh;
  const make = (tag, text, className) => {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  };

  const panel = make('section');
  if (panel.dataset) panel.dataset.settingsSection = 'local_vault';
  panel.setAttribute?.('data-settings-section', 'local_vault');
  if (typeof container.append === 'function') container.append(panel);
  else container.appendChild?.(panel);
  let pending = false;
  let disposed = false;
  let accounts = null;
  let cards = null;
  let feedback = '';

  function group(title, rows, loading, empty, renderRow) {
    const section = make('section');
    section.append(make('h3', title, 'd-h'));
    const list = make('div', '', 'v18-settings-group');
    section.append(list);
    if (!rows?.length) {
      list.append(make('p', pending && rows === null ? loading : empty, 'v18-pers-item'));
    }
    for (const row of rows || []) list.append(renderRow(row));
    return section;
  }

  function accountRow(entry) {
    const row = make('div', '', 'v18-pers-item v18-pers-head');
    const meta = make('div', '', 'v18-pers-meta');
    meta.append(make('b', entry.account), make('small', entry.origin));
    const masked = make('small', '••••••••');
    masked.setAttribute('aria-label', say('密码已隐藏', 'Password hidden'));
    meta.append(masked);
    row.append(meta);
    if (entry.status === 'revoked' || entry.status === 'expired') {
      row.append(make('span', entry.status === 'revoked' ? say('已撤销', 'Revoked') : say('已过期', 'Expired')));
    }

    const actions = make('div');
    for (const [op, title] of [['revoke', say('撤销', 'Revoke')], ['delete', say('删除', 'Delete')]]) {
      const button = make('button', title, 'v18-choice-btn');
      button.type = 'button';
      button.disabled = pending || (op === 'revoke' && entry.status === 'revoked');
      button.addEventListener('click', () => void mutate(entry.handle, op));
      actions.append(button);
    }
    row.append(actions);
    return row;
  }

  function cardRow(card) {
    const row = make('div', '', 'v18-pers-item v18-pers-head');
    const expiry = String(card.exp_month).padStart(2, '0') + '/' + String(card.exp_year).slice(-2);
    const meta = make('div', '', 'v18-pers-meta');
    meta.append(make('b', brands[card.network] || card.network),
                make('span', '•••• ' + card.last4), make('time', expiry));
    row.append(meta);
    if (card.card_ref) {
      const delBtn = make('button', say('删除', 'Delete'), 'v18-choice-btn');
      delBtn.type = 'button';
      delBtn.disabled = pending;
      delBtn.addEventListener('click', () => void deleteCard(card.card_ref));
      row.append(delBtn);
    }
    return row;
  }

  function render() {
    if (disposed) return;
    const inSettingsSlot = Boolean(container.hasAttribute?.('data-sc-vault-slot'));
    const heading = inSettingsSlot ? null : make('h2', say('本地保险库', 'Local Vault'), 'd-h');
    const status = make('p', feedback, 'v18-pers-item');
    status.setAttribute('role', 'status');
    status.hidden = !feedback;
    const children = [
      ...(heading ? [heading] : []), status,
      group(say('已保存的账号', 'Saved accounts'), accounts, say('正在加载…', 'Loading…'),
            accounts === null ? say('无法加载账号', 'Accounts unavailable') : say('暂无账号', 'No accounts saved'), accountRow),
      group(say('银行卡引用', 'Card references'), cards, say('正在加载…', 'Loading…'),
            cards === null ? say('无法加载卡片', 'Cards unavailable') : say('暂无卡片', 'No card references'), cardRow),
    ];
    if (typeof panel.replaceChildren === 'function') {
      panel.replaceChildren(...children);
    } else {
      panel.textContent = '';
      for (const child of children) {
        if (typeof panel.append === 'function') panel.append(child);
        else panel.appendChild?.(child);
      }
    }
  }

  async function load() {
    const [entryResult, cardResult] = await Promise.allSettled([
      ctx.http(BASE + '/entries'), ctx.http(BASE + '/cards'),
    ]);
    accounts = entryResult.status === 'fulfilled' ? entryResult.value.entries : null;
    cards = cardResult.status === 'fulfilled' ? cardResult.value.cards : null;
  }

  async function mutate(handle, op) {
    if (pending || disposed) return;
    pending = true;
    feedback = '';
    render();
    try {
      await ctx.http(BASE + '/entries/' + encodeURIComponent(handle) + '/' + op, { method: 'POST', body: {} });
      feedback = op === 'revoke' ? say('已撤销账号授权', 'Access revoked') : say('已删除账号', 'Account deleted');
    } catch {
      feedback = say('操作未完成，请重试。', 'The action could not be completed. Try again.');
    } finally {
      await load();
      pending = false;
      render();
    }
  }

  async function deleteCard(cardRef) {
    if (pending || disposed) return;
    pending = true;
    feedback = '';
    render();
    try {
      await ctx.http(BASE + '/cards/' + encodeURIComponent(cardRef) + '/delete', { method: 'POST', body: {} });
      feedback = say('已删除银行卡引用', 'Card reference deleted');
    } catch {
      feedback = say('操作未完成，请重试。', 'The action could not be completed. Try again.');
    } finally {
      await load();
      pending = false;
      render();
    }
  }

  async function refresh() {
    if (pending || disposed) return;
    pending = true;
    render();
    try {
      await load();
    } finally {
      pending = false;
      render();
    }
  }

  doc?.addEventListener?.('mimi:language', render);
  if (options.deferLoad) render();
  else void refresh();
  return {
    refresh,
    dispose() {
      disposed = true;
      doc?.removeEventListener?.('mimi:language', render);
      panel.remove?.();
    },
  };
}

export default {
  id: 'vault',
  mount(ctx) {
    const doc = ctx.root?.ownerDocument;
    let panel;
    let container;
    function mountSlot() {
      const next = doc?.querySelector('[data-settings-slot="local_vault"]');
      if (next === container) return;
      if (next?.querySelector?.('[data-settings-section="local_vault"]')) {
        panel?.dispose();
        panel = null;
        container = next;
        return;
      }
      panel?.dispose();
      container = next;
      panel = next ? mountLocalVaultPanel(ctx, next) : null;
    }
    const off = ctx.on?.('shell:render-panel', mountSlot);
    mountSlot();
    return () => {
      off?.();
      panel?.dispose();
    };
  },
};
