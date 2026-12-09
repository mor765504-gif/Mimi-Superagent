// Caller must prepend `const genuiDConfig={spaceId:NUMBER,page:LABEL,url:URL};`.
// Resume an existing assigned TaskSpace. Never creates or finishes a Space.
if(typeof genuiDConfig==='undefined'||!Number.isInteger(genuiDConfig.spaceId)||!genuiDConfig.page||!genuiDConfig.url)throw new Error('Explicit genuiDConfig spaceId/page/url required');
const task=await taskSpace(genuiDConfig.spaceId);
const page=task.page(genuiDConfig.page);
await page.goto(genuiDConfig.url);
await page.waitForFunction(()=>window.genuiD?.snapshot().reports.length>0);
console.log(await page.snapshot());
await page.click('#counter',{label:'increment sandbox App state'});
await page.focus('#range');
await page.keyboard.press('ArrowRight');
const range=await page.evaluate(()=>{
 const before=document.querySelector('#range').value;
 const patch=window.genuiD.patch('keyboard patch');
 return {before,after:document.querySelector('#range').value,patch};
});
await page.focus('#editor');
await page.keyboard.press('End');
await page.keyboard.type(' 新草稿');
const selection=await page.evaluate(()=>{
 const e=document.querySelector('#editor');e.setSelectionRange(2,5);
 const before={value:e.value,start:e.selectionStart,end:e.selectionEnd};
 window.genuiD.patch('selection patch');
 return {before,after:{value:e.value,start:e.selectionStart,end:e.selectionEnd,focused:document.activeElement===e}};
});
const previous=await page.evaluate(()=>window.genuiD.snapshot().reports.length);
await page.evaluate(()=>window.genuiD.ping());
await page.waitForFunction(n=>window.genuiD.snapshot().reports.length>n,previous);
const continuity=await page.evaluate(()=>window.genuiD.snapshot());
const motion=await page.evaluate(()=>{
 const root=document.querySelector('#host'),card=root.querySelector('.gu-card'),bar=root.querySelector('.gu-bar i');
 card.dataset.guEnter='true';
 const enabled={name:getComputedStyle(card).animationName,duration:getComputedStyle(card).animationDuration,bar:getComputedStyle(bar).transitionDuration};
 root.dataset.genuiMotion='false';
 const disabled={name:getComputedStyle(card).animationName,bar:getComputedStyle(bar).transitionDuration};
 root.dataset.genuiMotion='true';return {enabled,disabled};
});
await page.cdp('Emulation.setEmulatedMedia',{features:[{name:'prefers-reduced-motion',value:'reduce'}]});
let reduced;
try {
 reduced=await page.evaluate(()=>({matches:matchMedia('(prefers-reduced-motion:reduce)').matches,animation:getComputedStyle(document.querySelector('.gu-card')).animationName,bar:getComputedStyle(document.querySelector('.gu-bar i')).transitionDuration}));
} finally { await page.cdp('Emulation.setEmulatedMedia',{features:[]}); }
const assert=(condition,message)=>{if(!condition)throw new Error(message);};
assert(range.before===range.after,'range changed during patch');
assert(JSON.stringify(selection.before)===JSON.stringify({value:selection.after.value,start:selection.after.start,end:selection.after.end})&&selection.after.focused,'selection/focus changed');
assert(continuity.sameNode&&continuity.sameWindow&&continuity.loads===1&&continuity.historyMutations===0,'App/DOM continuity failed');
assert(new Set(continuity.reports.map(x=>x.nonce)).size===1&&continuity.reports.at(-1).state===1,'App document/state changed');
assert(motion.enabled.duration==='0.16s'&&motion.enabled.bar==='0.24s'&&motion.disabled.name==='none'&&motion.disabled.bar==='0s','motion contract failed');
assert(reduced.matches&&reduced.animation==='none'&&reduced.bar==='0s','reduced motion failed');
console.log(JSON.stringify({status:'PASS',stage:'module-browser',time:new Date().toISOString(),scope:'actual guMorph/guDoc/CSS fixture, normal-entry integration NOT_RUN',range,selection,continuity,motion,reduced},null,2));
console.log(await page.snapshot());
// Root owns the whole TaskSpace lifecycle. Leave p1 assigned and never finish here.
