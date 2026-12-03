// Shared test DOM + isolated VM confined-iframe harness for V17P-W10
// Compatible with both `bun test` and `node --test`.

import vm from 'node:vm';

const VOID_TAGS = new Set([
  'img', 'br', 'hr', 'input', 'meta', 'link', 'area', 'base', 'col', 'embed', 'source', 'track', 'wbr',
]);

function decodeEntities(str) {
  return String(str ?? '')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

function parseAttrs(raw) {
  const attrs = {};
  const re = /([a-zA-Z_:][\w:.-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+)))?/g;
  let m;
  while ((m = re.exec(raw))) {
    const val = m[2] ?? m[3] ?? m[4] ?? '';
    attrs[m[1]] = decodeEntities(val);
  }
  return attrs;
}

export function createTestDom({ theme = 'dark', lang = 'zh-CN', viewportWidth = 1280 } = {}) {
  let nextTimerId = 1;
  const intervals = new Map();
  const timeouts = new Map();

  class TestElement {
    constructor(tag = 'div', attrs = {}, ownerDocument = null) {
      this.tagName = String(tag).toUpperCase();
      this.nodeType = 1;
      this.ownerDocument = ownerDocument;
      this._attrs = new Map();
      this.children = [];
      this.parentElement = null;
      this.parentNode = null;
      this.isConnected = true;
      this._text = '';
      this._html = '';
      this.hidden = false;
      this.disabled = false;
      this.value = '';
      this.contentWindow = null;
      this.listeners = new Map();

      const styleMap = new Map();
      this.style = new Proxy(
        {
          setProperty(k, v) { styleMap.set(k, String(v)); },
          getPropertyValue(k) { return styleMap.get(k) || ''; },
        },
        {
          get(target, prop) {
            if (prop in target) return target[prop];
            return styleMap.get(String(prop)) || '';
          },
          set(target, prop, val) {
            styleMap.set(String(prop), String(val ?? ''));
            return true;
          },
        },
      );

      this.classList = {
        contains: cls => this.className.split(/\s+/).filter(Boolean).includes(cls),
        add: (...names) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          for (const n of names) if (n) s.add(n);
          this.setAttribute('class', [...s].join(' '));
        },
        remove: (...names) => {
          const s = new Set(this.className.split(/\s+/).filter(Boolean));
          for (const n of names) s.delete(n);
          this.setAttribute('class', [...s].join(' '));
        },
      };

      this.dataset = new Proxy(
        {},
        {
          get: (_, prop) => {
            const attr = `data-${String(prop).replace(/[A-Z]/g, c => `-${c.toLowerCase()}`)}`;
            return this._attrs.get(attr);
          },
          set: (_, prop, val) => {
            const attr = `data-${String(prop).replace(/[A-Z]/g, c => `-${c.toLowerCase()}`)}`;
            this.setAttribute(attr, String(val));
            return true;
          },
          deleteProperty: (_, prop) => {
            const attr = `data-${String(prop).replace(/[A-Z]/g, c => `-${c.toLowerCase()}`)}`;
            this.removeAttribute(attr);
            return true;
          },
        },
      );

      for (const [k, v] of Object.entries(attrs)) {
        if (v !== undefined && v !== null) this.setAttribute(k, v);
      }
      if (this.tagName === 'INPUT' && this._attrs.has('value')) {
        this.value = this._attrs.get('value');
      }
    }

    get id() { return this.getAttribute('id') || ''; }
    set id(v) { this.setAttribute('id', v); }

    get className() { return this._attrs.get('class') || ''; }
    set className(v) { this.setAttribute('class', String(v ?? '')); }

    get textContent() {
      if (this.children.length > 0) return this.children.map(c => c.textContent).join('');
      return this._text;
    }
    set textContent(v) {
      this.replaceChildren();
      this._html = '';
      this._text = String(v ?? '');
      if (this.tagName === 'TEXTAREA') this.value = this._text;
    }

    get innerHTML() {
      if (this._html) return this._html;
      if (this.children.length > 0) return this.children.map(c => c.outerHTML).join('');
      return this._text;
    }
    set innerHTML(v) {
      this.replaceChildren();
      const htmlStr = String(v ?? '');
      this._html = htmlStr;
      if (!htmlStr) {
        this._text = '';
        return;
      }
      if (!htmlStr.includes('<')) {
        this._text = decodeEntities(htmlStr);
        return;
      }
      const parsed = parseHtmlInto(htmlStr, this, this.ownerDocument);
      this.children = parsed;
      if (parsed.length === 0) {
        this._text = decodeEntities(htmlStr.replace(/<[^>]+>/g, ''));
      }
    }

    get outerHTML() {
      const tag = this.tagName.toLowerCase();
      const attrStr = [...this._attrs.entries()].map(([k, v]) => `${k}="${v}"`).join(' ');
      const open = attrStr ? `<${tag} ${attrStr}>` : `<${tag}>`;
      if (VOID_TAGS.has(tag)) return open;
      return `${open}${this.innerHTML}</${tag}>`;
    }

    setAttribute(name, val) {
      const k = String(name).toLowerCase();
      this._attrs.set(k, String(val));
      if (k === 'hidden') this.hidden = true;
      if (k === 'disabled') this.disabled = true;
      if (k === 'value' && this.tagName === 'INPUT') this.value = String(val);
    }

    getAttribute(name) {
      const k = String(name).toLowerCase();
      return this._attrs.has(k) ? this._attrs.get(k) : null;
    }

    hasAttribute(name) {
      return this._attrs.has(String(name).toLowerCase());
    }

    removeAttribute(name) {
      const k = String(name).toLowerCase();
      this._attrs.delete(k);
      if (k === 'hidden') this.hidden = false;
      if (k === 'disabled') this.disabled = false;
    }

    append(...nodes) {
      for (const n of nodes) {
        if (!n || typeof n !== 'object') continue;
        if (n.parentElement) n.remove();
        n.parentElement = this;
        n.parentNode = this;
        n.isConnected = this.isConnected;
        this.children.push(n);
      }
    }

    insertBefore(node, ref) {
      if (!node || typeof node !== 'object') return node;
      if (node.parentElement) node.remove();
      node.parentElement = this;
      node.parentNode = this;
      node.isConnected = this.isConnected;
      const idx = ref ? this.children.indexOf(ref) : -1;
      if (idx >= 0) this.children.splice(idx, 0, node);
      else this.children.push(node);
      return node;
    }

    replaceChildren(...nodes) {
      for (const c of this.children) {
        c.parentElement = null;
        c.parentNode = null;
        c.isConnected = false;
      }
      this.children = [];
      this._text = '';
      this._html = '';
      if (nodes.length > 0) this.append(...nodes);
    }

    remove() {
      if (this.parentElement) {
        const idx = this.parentElement.children.indexOf(this);
        if (idx >= 0) this.parentElement.children.splice(idx, 1);
      }
      this.parentElement = null;
      this.parentNode = null;
      this.isConnected = false;
    }

    matches(selectorList) {
      return String(selectorList)
        .split(',')
        .map(s => s.trim())
        .filter(Boolean)
        .some(part => {
          let rest = part;
          const tagMatch = rest.match(/^[a-zA-Z][\w-]*/);
          if (tagMatch) {
            if (this.tagName !== tagMatch[0].toUpperCase()) return false;
            rest = rest.slice(tagMatch[0].length);
          }
          for (const m of rest.matchAll(/#([a-zA-Z0-9_-]+)/g)) {
            if (this.getAttribute('id') !== m[1]) return false;
          }
          const attrRe = /\[([a-zA-Z0-9_:-]+)(?:=["']?([^"'\]]*)["']?)?\]/g;
          let am;
          while ((am = attrRe.exec(rest)) !== null) {
            const [, attrName, expected] = am;
            if (!this.hasAttribute(attrName)) return false;
            if (expected !== undefined && this.getAttribute(attrName) !== expected) return false;
          }
          const stripped = rest.replace(/#[a-zA-Z0-9_-]+/g, '').replace(attrRe, '');
          const classes = stripped.split('.').map(c => c.trim()).filter(Boolean);
          return classes.every(cls => this.classList.contains(cls));
        });
    }

    closest(selector) {
      let cur = this;
      while (cur) {
        if (cur.matches(selector)) return cur;
        cur = cur.parentElement;
      }
      return null;
    }

    querySelectorAll(selector) {
      const out = [];
      const walk = node => {
        for (const child of node.children) {
          if (child.matches(selector)) out.push(child);
          walk(child);
        }
      };
      walk(this);
      return out;
    }

    querySelector(selector) {
      return this.querySelectorAll(selector)[0] || null;
    }

    addEventListener(type, fn) {
      if (!this.listeners.has(type)) this.listeners.set(type, new Set());
      this.listeners.get(type).add(fn);
    }

    removeEventListener(type, fn) {
      this.listeners.get(type)?.delete(fn);
    }

    dispatchEvent(event) {
      let cur = this;
      while (cur) {
        for (const fn of [...(cur.listeners.get(event.type) || [])]) {
          fn(event);
        }
        if (!event.bubbles) break;
        cur = cur.parentElement;
      }
      return true;
    }

    click() {
      if (this.disabled) return;
      let prevented = false;
      this.dispatchEvent({
        type: 'click',
        bubbles: true,
        target: this,
        get defaultPrevented() { return prevented; },
        preventDefault() { prevented = true; },
      });
    }
  }

  function parseHtmlInto(html, rootParent, ownerDoc) {
    // Strip <script> and <style> blocks during lightweight element tree construction
    // (scripts are separately extracted and executed in isolated VM when mounting confined iframes).
    const withoutRawBlocks = html
      .replace(/<script\b[^>]*>[\s\S]*?<\/script>/gi, '')
      .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, '');
    const stack = [rootParent];
    const topChildren = [];
    const tokenRe = /<\/?([a-zA-Z][\w-]*)([^>]*)>|([^<]+)/g;
    let m;
    while ((m = tokenRe.exec(withoutRawBlocks)) !== null) {
      if (m[3] !== undefined) {
        const cur = stack[stack.length - 1];
        if (cur && cur !== rootParent) {
          cur._text += decodeEntities(m[3]);
          if (cur.tagName === 'TEXTAREA') cur.value = cur._text;
        }
        continue;
      }
      const raw = m[0];
      const tag = m[1].toLowerCase();
      const isClose = raw.startsWith('</');
      const isVoid = raw.endsWith('/>') || VOID_TAGS.has(tag);
      if (isClose) {
        for (let i = stack.length - 1; i > 0; i -= 1) {
          if (stack[i].tagName === tag.toUpperCase()) {
            stack.length = i;
            break;
          }
        }
        continue;
      }
      const parent = stack[stack.length - 1];
      const node = new TestElement(tag, parseAttrs(m[2] || ''), ownerDoc);
      if (parent === rootParent) {
        node.parentElement = rootParent;
        node.parentNode = rootParent;
        topChildren.push(node);
      } else {
        parent.append(node);
      }
      if (!isVoid) stack.push(node);
    }
    return topChildren;
  }

  const winListeners = new Map();
  const win = {
    innerWidth: viewportWidth,
    origin: 'http://127.0.0.1:18268',
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, new Set());
      winListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      winListeners.get(type)?.delete(fn);
    },
    dispatchEvent(event) {
      for (const fn of [...(winListeners.get(event.type) || [])]) {
        fn(event);
      }
      return true;
    },
    listenerCount(type) {
      return winListeners.get(type)?.size || 0;
    },
    matchMedia: query => ({
      matches: query.includes('max-width: 520px') ? viewportWidth <= 520 : false,
      addEventListener() {},
      removeEventListener() {},
    }),
    setInterval(fn, ms) {
      const id = nextTimerId++;
      intervals.set(id, { fn, ms });
      return id;
    },
    clearInterval(id) { intervals.delete(id); },
    setTimeout(fn, ms) {
      const id = nextTimerId++;
      timeouts.set(id, { fn, ms });
      return id;
    },
    clearTimeout(id) { timeouts.delete(id); },
  };

  const doc = {
    documentElement: new TestElement('html', { lang, 'data-theme': theme }, null),
    head: null,
    body: null,
    defaultView: win,
    createElement(tag) {
      return new TestElement(tag, {}, doc);
    },
    getElementById(id) {
      return doc.body?.querySelector(`#${id}`) || null;
    },
    querySelector(sel) {
      return doc.head?.querySelector(sel) || doc.body?.querySelector(sel) || null;
    },
    querySelectorAll(sel) {
      return [
        ...(doc.head?.querySelectorAll(sel) || []),
        ...(doc.body?.querySelectorAll(sel) || []),
      ];
    },
  };
  doc.documentElement.ownerDocument = doc;
  doc.head = new TestElement('head', {}, doc);
  doc.body = new TestElement('body', {}, doc);
  doc.documentElement.append(doc.head, doc.body);

  return { doc, win, intervals, timeouts };
}

/**
 * Execute a confined `<iframe sandbox="allow-scripts" srcdoc="...">` inside an isolated `node:vm`
 * opaque-origin (`origin === 'null'`) realm with ZERO access to host document, cookies, or network.
 */
export function bootConfinedSrcdocVm(iframe, hostWin) {
  const srcdoc = String(iframe.getAttribute('srcdoc') || '');
  const guestDom = createTestDom({
    theme: srcdoc.includes('data-theme="dark"') ? 'dark' : 'light',
    lang: 'en',
  });
  const bodyMatch = srcdoc.match(/<body\b[^>]*>([\s\S]*?)<\/body>/i);
  guestDom.doc.body.innerHTML = bodyMatch ? bodyMatch[1] : srcdoc;

  // Enforce sandbox="allow-scripts" (without allow-same-origin) opaque origin cookie block
  Object.defineProperty(guestDom.doc, 'cookie', {
    get() {
      throw new Error("SecurityError: Failed to read the 'cookie' property from 'Document': The document is sandboxed and lacks the 'allow-same-origin' flag.");
    },
    set() {
      throw new Error("SecurityError: Failed to set the 'cookie' property on 'Document'");
    },
  });

  const guestListeners = new Map();
  const postedToGuest = [];
  const postedToHost = [];

  const guestContentWindow = {
    origin: 'null',
    addEventListener(type, fn) {
      if (!guestListeners.has(type)) guestListeners.set(type, new Set());
      guestListeners.get(type).add(fn);
    },
    removeEventListener(type, fn) {
      guestListeners.get(type)?.delete(fn);
    },
    postMessage(data, _targetOrigin) {
      const cloned = JSON.parse(JSON.stringify(data));
      postedToGuest.push(cloned);
      const ev = { type: 'message', data: cloned, origin: 'null', source: hostWin };
      for (const fn of [...(guestListeners.get('message') || [])]) {
        fn(ev);
      }
    },
  };

  const parentProxy = Object.freeze({
    postMessage(data, _targetOrigin) {
      const cloned = JSON.parse(JSON.stringify(data));
      postedToHost.push(cloned);
      hostWin.dispatchEvent({
        type: 'message',
        data: cloned,
        origin: 'null',
        source: guestContentWindow,
      });
    },
  });

  const sandboxGlobals = {
    window: null,
    self: null,
    parent: parentProxy,
    top: Object.freeze({}), // cross-origin restricted stub
    document: guestDom.doc,
    origin: 'null',
    console: { info() {}, warn() {}, error() {}, log() {} },
    Promise,
    Map,
    Set,
    Object,
    String,
    Number,
    Boolean,
    Array,
    JSON,
    Error,
    Math,
    Date,
    setTimeout,
    clearTimeout,
    addEventListener: guestContentWindow.addEventListener.bind(guestContentWindow),
    removeEventListener: guestContentWindow.removeEventListener.bind(guestContentWindow),
    postMessage: guestContentWindow.postMessage.bind(guestContentWindow),
  };
  sandboxGlobals.window = sandboxGlobals;
  sandboxGlobals.self = sandboxGlobals;

  // In real browsers, `iframe.contentWindow` exists on the mounted `<iframe>` BEFORE `srcdoc` scripts execute.
  iframe.contentWindow = guestContentWindow;
  guestContentWindow.document = guestDom.doc;
  guestContentWindow.postedToGuest = postedToGuest;
  guestContentWindow.postedToHost = postedToHost;

  const context = vm.createContext(sandboxGlobals);
  for (const scriptMatch of srcdoc.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)) {
    vm.runInContext(scriptMatch[1], context, { timeout: 2000 });
  }

  guestContentWindow.vmGlobals = sandboxGlobals;
  return guestContentWindow;
}

export function createEventBus() {
  const handlers = new Map();
  return {
    on(name, fn) {
      if (!handlers.has(name)) handlers.set(name, new Set());
      handlers.get(name).add(fn);
      return () => handlers.get(name)?.delete(fn);
    },
    emit(name, payload) {
      for (const fn of [...(handlers.get(name) || [])]) {
        fn(payload);
      }
    },
  };
}
