// Minimal DOM shape for the feature-owned slot; browser behavior is tested separately.
export function panelFixture(){
  let slot=null, raw='';
  const doc={activeElement:null,querySelector:()=>({}),head:{append(){}},addEventListener(){},removeEventListener(){},
    createElement:()=>({dataset:{},innerHTML:'',querySelector:()=>null})};
  return {ownerDocument:doc,querySelector:()=>slot,prepend(node){slot=node;},
    get innerHTML(){return slot?.innerHTML ?? raw;},set innerHTML(value){slot=null;raw=value;}};
}
