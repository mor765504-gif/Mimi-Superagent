import {language} from '../i18n.js';
const tr=(doc,zh,en)=>language(doc)==='en'?en:zh;
// U20 read-only output/evidence projection. No in-memory ARTS fallback.
export const escapeHTML = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const e = escapeHTML;

export function artifactKey(item) {
  const ref = item?.material_ref;
  if (!ref || typeof ref !== 'object' || Array.isArray(ref)) throw new Error(tr(globalThis.document,'材料引用缺失','Material reference missing'));
  // Stable identity from the producer, never a display index or local path.
  return JSON.stringify(Object.fromEntries(Object.keys(ref).sort().map(k => [k, ref[k]])));
}

export function renderArtifacts(items, taskId, doc) {
  if (!Array.isArray(items)) throw new Error(tr(globalThis.document,'产物返回格式无效','Invalid artifact response'));
  return items.length ? `<div class="arts">${items.map(item => `<button class="artchip" data-act="art" data-task-id="${e(taskId)}" data-id="${e(artifactKey(item))}"><svg class="ico"><use href="#i-file"/></svg>${item.name||item.title?e(item.name||item.title):`<span data-delivery-artifact-fallback>${tr(doc,'产物','Artifact')}</span>`}</button>`).join('')}</div>` : `<p class="ro" data-delivery-empty>${tr(doc,'暂无授权产物。','No authorized artifacts.')}</p>`;
}

export function renderRuns(data) {
  const rows = data.evidence || [];
  return rows.map(row => `<div class="run"><b>${e(row.command_ref)}</b><span class="s">${e(row.outcome)} · ${e(row.producer)} · ${e(row.environment_ref)}</span><time>${e(row.observed_at)}</time><div class="code">${e(row.candidate_sha)}\n${e(row.target_sha)}\n${e((row.output_refs || []).join('\n'))}</div></div>`).join('') + `<div class="code">${e((data.output_refs || []).join('\n'))}</div>`;
}

export function renderGithub(data) {
  // Native monitor schema stays intact; rendering values as text retains branch,
  // PR/check status and observation times without treating monitor HTML as trusted.
  return `<div class="code">${e(JSON.stringify(data, null, 2))}</div>`;
}

export function renderPreview(data, doc) {
  if (typeof data.content_base64 === 'string') {
    const raw = atob(data.content_base64);
    const bytes = Uint8Array.from(raw, c => c.charCodeAt(0));
    if (bytes.length !== data.bytes) throw new Error(tr(globalThis.document,'原件长度不匹配','Original length mismatch'));
    const mime = data.material_ref?.mime || 'application/octet-stream';
    if (/^text\/|^application\/(json|xml|javascript)/i.test(mime)) {
      return `<div class="code">${e(new TextDecoder().decode(bytes))}</div>`;
    }
    throw Object.assign(new Error(tr(globalThis.document,'请通过材料原件入口查看此类型','Use the original material entry for this type')), {code:'BINARY_PREVIEW_REQUIRED'});
  }
  // U09 original/preview responses can supply readable text. URL grants stay
  // same-origin; the browser never opens raw output_refs or private host paths.
  if (typeof data.content === 'string' || typeof data.text === 'string') {
    return `<div class="code">${e(data.content ?? data.text)}</div>`;
  }
  const url = data.preview_url || data.url;
  if (typeof url === 'string' && url.startsWith('/api/') && !url.includes('\\') && !/[\u0000-\u001f]/.test(url)) {
    return `<a class="artchip" href="${e(url)}" target="_blank" rel="noopener noreferrer" data-delivery-source-link>${tr(doc,'打开授权原件','Open authorized original')}</a>`;
  }
  throw Object.assign(new Error(tr(globalThis.document,'授权预览未提供可读取内容','Authorized preview has no readable content')), {code: 'PREVIEW_UNAVAILABLE'});
}

export function createArtifactPreview(data, doc) {
  const mime = data.material_ref?.mime || 'application/octet-stream';
  if (typeof data.content_base64 !== 'string' || /^text\/|^application\/(json|xml|javascript)/i.test(mime)) {
    return {html:renderPreview(data,doc)};
  }
  const bytes=Uint8Array.from(atob(data.content_base64),c=>c.charCodeAt(0));
  if (bytes.length!==data.bytes) throw new Error(tr(globalThis.document,'原件长度不匹配','Original length mismatch'));
  const url=URL.createObjectURL(new Blob([bytes],{type:mime}));
  const image=/^image\/(png|jpeg|gif|webp|avif)$/i.test(mime);
  return {html:(image?`<img src="${url}" alt="${e(data.material_ref.original_name)}" style="max-width:100%">`:'')+`<a class="artchip" href="${url}" target="_blank" rel="noopener noreferrer" download="${e(data.material_ref.original_name || 'artifact')}" data-delivery-source-link>${tr(doc,'打开授权原件','Open authorized original')}</a>`,dispose:()=>URL.revokeObjectURL(url)};
}
