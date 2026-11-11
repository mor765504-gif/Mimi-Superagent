// Shell owns follow intent across topology, cooperative patches and late layout.
export function createThreadScroll(scroller, thread, {enabled=()=>true}={}) {
  const doc=thread.ownerDocument, win=doc.defaultView;
  let following=scroller.scrollHeight-scroller.clientHeight-scroller.scrollTop<=2;
  let frame=null, session=null, disposed=false;
  let knownTop=scroller.scrollTop;
  const atBottom=()=>scroller.scrollHeight-scroller.clientHeight-scroller.scrollTop<=2;
  const selecting=()=>{
    const selection=doc.getSelection?.();
    return selection && !selection.isCollapsed &&
      (thread.contains(selection.anchorNode)||thread.contains(selection.focusNode));
  };
  // Content growth changes the gap without changing user intent. Only a
  // changed scroll position or a selection can retire an in-flight follow.
  function userPosition(){
    if(scroller.scrollTop!==knownTop){following=atBottom();knownTop=scroller.scrollTop;}
    if(selecting())following=false;
  }
  function changed(){
    if(disposed||!enabled()||frame!==null)return;
    frame=win.requestAnimationFrame(()=>{
      frame=null;
      if(disposed||!enabled())return;
      userPosition();
      if(following&&!atBottom()){scroller.scrollTop=scroller.scrollHeight;knownTop=scroller.scrollTop;}
    });
  }
  function beforeChange(){
    if(!enabled())return;
    userPosition();
  }
  function select(key){
    if(key===session)return;
    session=key;following=true;knownTop=scroller.scrollTop;
    changed();
  }
  const observer=win.ResizeObserver?new win.ResizeObserver(changed):null;
  observer?.observe(thread);observer?.observe(scroller);
  scroller.addEventListener('scroll',userPosition,{passive:true});
  doc.addEventListener('selectionchange',userPosition);
  return {beforeChange,changed,select,dispose(){
    disposed=true;observer?.disconnect();
    if(frame!==null)win.cancelAnimationFrame(frame);
    scroller.removeEventListener('scroll',userPosition);
    doc.removeEventListener('selectionchange',userPosition);
  }};
}
