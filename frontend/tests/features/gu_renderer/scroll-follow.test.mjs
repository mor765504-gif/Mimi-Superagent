import test from 'node:test';
import assert from 'node:assert/strict';
import {createThreadScroll} from '../../../web/shared/ui/thread-scroll.js';
function fixture(initialTop=395.5){
 const frames=new Map(),events=new Map();let id=0,resize,selection=null,writes=0,top=initialTop,height=1224;
 const win={requestAnimationFrame:fn=>{frames.set(++id,fn);return id;},cancelAnimationFrame:id=>frames.delete(id),
  ResizeObserver:class {constructor(fn){resize=fn;}observe(){}disconnect(){}}};
 const doc={defaultView:win,getSelection:()=>selection,addEventListener:(n,fn)=>events.set(n,fn),removeEventListener:n=>events.delete(n)};
 const thread={ownerDocument:doc,contains:n=>n===thread};
 const scroller={get scrollHeight(){return height},set scrollHeight(v){height=v;top=Math.min(top,Math.max(0,height-828));},clientHeight:828,get scrollTop(){return top},set scrollTop(v){writes++;top=Math.max(0,Math.min(v,this.scrollHeight-this.clientHeight));},addEventListener:(n,fn)=>events.set(n,fn),removeEventListener:n=>events.delete(n)};
 const owner=createThreadScroll(scroller,thread);
 return {owner,scroller,thread,frames,get writes(){return writes},
  flush(){const batch=[...frames.values()];frames.clear();batch.forEach(fn=>fn());},
  user(v,dispatch=true){top=v;if(dispatch)events.get('scroll')();},resize:()=>resize(),
  select(){selection={isCollapsed:false,anchorNode:thread};events.get('selectionchange')();}};
}
test('gap 0.5 before topology + delayed patch follows all appended height',()=>{
 const f=fixture();f.owner.beforeChange();f.scroller.scrollHeight+=100;f.owner.changed();f.owner.beforeChange();f.scroller.scrollHeight+=402;f.owner.changed();
 assert.equal(f.frames.size,1);assert.equal(f.writes,0);f.flush();assert.equal(f.scroller.scrollHeight-f.scroller.clientHeight-f.scroller.scrollTop,0);
});
test('history append and unchanged theme preserve historical reading position',()=>{
 const f=fixture();f.user(240);f.owner.beforeChange();f.scroller.scrollHeight+=502;f.owner.changed();f.flush();assert.equal(f.scroller.scrollTop,240);assert.equal(f.writes,0);
 f.owner.beforeChange();f.owner.changed();f.flush();assert.equal(f.scroller.scrollTop,240);assert.equal(f.writes,0);
});
for(const dispatch of [true,false])test(`user scroll during delayed patch cancels follow, scroll event delivered=${dispatch}`,()=>{
 const f=fixture();f.owner.beforeChange();f.scroller.scrollHeight+=502;f.owner.changed();f.user(240,dispatch);f.flush();assert.equal(f.scroller.scrollTop,240);
 f.resize();f.flush();assert.equal(f.scroller.scrollTop,240);
 // Returning to the bottom explicitly enables future following.
 f.user(f.scroller.scrollHeight-f.scroller.clientHeight);f.owner.beforeChange();f.scroller.scrollHeight+=80;f.owner.changed();f.flush();assert.equal(f.scroller.scrollTop,978);
});
test('ResizeObserver late height growth keeps intent across repeated frames',()=>{
 const f=fixture();f.owner.beforeChange();f.owner.changed();f.flush();f.scroller.scrollHeight+=250;f.resize();
 // A new cooperative slice may start after layout but before the follow callback.
 f.owner.beforeChange();f.scroller.scrollHeight+=252;f.owner.changed();f.flush();assert.equal(f.scroller.scrollTop,898);
 f.user(240);f.scroller.scrollHeight+=50;f.resize();f.flush();assert.equal(f.scroller.scrollTop,240);
});
test('selection survives append and new session cancels stale history intent',()=>{
 const f=fixture();f.owner.select('old');f.flush();f.select();f.owner.beforeChange();f.scroller.scrollHeight+=502;f.owner.changed();f.flush();assert.equal(f.scroller.scrollTop,395.5);
 f.owner.dispose();assert.equal(f.frames.size,0);
 const next=fixture();next.owner.select('old');next.flush();next.user(240);next.owner.beforeChange();next.owner.changed();next.owner.select('new');next.scroller.scrollHeight=1000;next.flush();assert.equal(next.scroller.scrollTop,172);
 next.user(60);next.owner.select('new');next.owner.beforeChange();next.owner.changed();next.flush();assert.equal(next.scroller.scrollTop,60);
});

test('unchanged theme while following performs no scroll write and disposal cancels queued work',()=>{
 const f=fixture();f.owner.beforeChange();f.owner.changed();f.flush();assert.equal(f.writes,0);
 f.resize();f.owner.dispose();f.flush();assert.equal(f.writes,0);
});

test('pre-existing history position is captured before the first topology change',()=>{
 const f=fixture(240);f.owner.beforeChange();f.scroller.scrollHeight+=502;f.owner.changed();f.flush();
 assert.equal(f.scroller.scrollTop,240);assert.equal(f.writes,0);
});
