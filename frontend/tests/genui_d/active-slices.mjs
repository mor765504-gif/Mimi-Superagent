// Test-only measurement around native callbacks, with unchanged scheduling semantics.
export function measureAnimationFrames(win,{limit=100000,context=()=>({})}={}) {
  const native=win.requestAnimationFrame;
  const samples=[];
  let dropped=0;
  const wrapped=function(callback){
    return native.call(win,timestamp=>{
      const started=win.performance.now();
      const metadata=context();
      try { return callback(timestamp); }
      finally {
        const ended=win.performance.now();
        if(samples.length<limit)samples.push({...metadata,after:context(),start:started,end:ended,activeCallbackMs:ended-started});
        else dropped++;
      }
    });
  };
  win.requestAnimationFrame=wrapped;
  return {snapshot:()=>({samples:samples.map(s=>({...s})),dropped,
    semantics:'synchronous native callback elapsed only, including forced layout/GC; idle frame waits excluded'}),
    reset:()=>{samples.length=0;dropped=0;},
    restore:()=>{if(win.requestAnimationFrame===wrapped)win.requestAnimationFrame=native;}};
}
