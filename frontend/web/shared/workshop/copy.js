import {language} from '../i18n.js';
const escape = value => String(value).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
// Fixed UI only. Names, responses and request bodies are never passed here.
export const copy = (zh,en) => `<span data-workshop-copy data-zh="${escape(zh)}" data-en="${escape(en)}">${escape(language()==='en'?en:zh)}</span>`;
export function mountCopy(ctx){
 const doc=ctx.root?.ownerDocument || globalThis.document;
 if(!doc || !ctx.root) return ()=>{};
 const paint=()=>{const en=language(doc)==='en';for(const node of ctx.root.querySelectorAll('[data-workshop-copy]')){const text=en?node.dataset.en:node.dataset.zh;if(node.textContent!==text)node.textContent=text;}for(const node of ctx.root.querySelectorAll('[data-workshop-title-zh]')){const text=en?node.dataset.workshopTitleEn:node.dataset.workshopTitleZh;if(node.getAttribute('title')!==text)node.setAttribute('title',text);}for(const node of ctx.root.querySelectorAll('[data-workshop-aria-zh]')){const text=en?node.dataset.workshopAriaEn:node.dataset.workshopAriaZh;if(node.getAttribute('aria-label')!==text)node.setAttribute('aria-label',text);}};
 doc.addEventListener('mimi:language',paint);
 const observer=globalThis.MutationObserver ? new MutationObserver(paint) : null;
 observer?.observe(ctx.root,{subtree:true,childList:true}); paint();
 return ()=>{observer?.disconnect();doc.removeEventListener('mimi:language',paint);};
}
