// Motion is decorative; current textual state remains authoritative.
export function mountMascotMotion(root){
 const media=matchMedia('(prefers-reduced-motion: reduce)');let frame=0,pointer,animation,mascot,intersecting=false;
 const visible=el=>{if(!el||!intersecting||document.hidden||media.matches||root.inert)return false;const r=el.getBoundingClientRect();return r.width>0&&r.height>0&&r.bottom>0&&r.top<innerHeight&&r.right>0&&r.left<innerWidth;};
 const reset=()=>{cancelAnimationFrame(frame);frame=0;animation?.cancel();animation=null;mascot?.style.removeProperty('--lx');mascot?.style.removeProperty('--ly');};
 const sync=()=>{root.classList.toggle('motion-paused',document.hidden||media.matches||root.inert);reset();};
 const update=()=>{const next=root.querySelector('#thread .hero .mimi');if(next!==mascot){reset();if(mascot){observer.unobserve(mascot);mascot.classList.remove('motion-active');}mascot=next;intersecting=false;if(mascot)observer.observe(mascot);}mascot?.classList.toggle('motion-active',visible(mascot));if(!visible(mascot))reset();};
 const observer=new IntersectionObserver(entries=>{for(const entry of entries){if(entry.target===mascot)intersecting=entry.isIntersecting&&entry.intersectionRatio>0;}update();});
 const mutations=new MutationObserver(()=>{update();sync();});mutations.observe(root,{childList:true,subtree:true,attributes:true,attributeFilter:['inert']});
 const move=e=>{if(!visible(mascot))return;pointer={x:e.clientX,y:e.clientY};if(frame)return;frame=requestAnimationFrame(()=>{frame=0;if(!visible(mascot))return;const r=mascot.getBoundingClientRect(),dx=pointer.x-r.left-r.width/2,dy=pointer.y-r.top-r.height/2,span=Math.max(Math.hypot(dx,dy),1),reach=Math.min(span/320,1);mascot.style.setProperty('--lx',dx/span*reach*15+'px');mascot.style.setProperty('--ly',dy/span*reach*9+'px');});};
 const jump=e=>{if(!visible(mascot)||!mascot.contains(e.target))return;animation?.cancel();animation=mascot.querySelector('.m-hop').animate([{transform:'scale(1)'},{transform:'translateY(-45px)',offset:.5},{transform:'scale(1)'}],{duration:620,easing:'ease-in-out'});};
 const changed=()=>{sync();update();};
 media.addEventListener('change',changed);document.addEventListener('visibilitychange',changed);root.addEventListener('pointermove',move,{passive:true});root.addEventListener('click',jump);root.addEventListener('scroll',update,true);update();sync();
 return ()=>{reset();observer.disconnect();mutations.disconnect();media.removeEventListener('change',changed);document.removeEventListener('visibilitychange',changed);root.removeEventListener('pointermove',move);root.removeEventListener('click',jump);root.removeEventListener('scroll',update,true);mascot?.classList.remove('motion-active');root.classList.remove('motion-paused');};
}
