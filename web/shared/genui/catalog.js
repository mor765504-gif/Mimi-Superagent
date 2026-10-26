// Extracted from fixed workshop-panel.html; U13 is the only handwritten catalog owner.
export const CATALOG_VERSION = "mimi-ui/1";
export const GU_CAT={
 Card:{p:{title:'s',sub:'s',tone:['plain','ok','warn']}},
 Row:{p:{}},
 Stat:{p:{label:'s',value:'s',sub:'s',tone:['plain','ok','warn']},need:['label','value']},
 Text:{p:{muted:'b'}},
 Slider:{p:{name:'id',label:'s',min:'n',max:'n',step:'n',value:'n',unit:'s'},need:['name']},
 Choice:{p:{name:'id',label:'s',options:'s',value:'s'},need:['name','options']},
 Checklist:{p:{name:'id'},need:['name']},
 Item:{p:{done:'b',sub:'s'}},
 Table:{p:{cols:'s'},need:['cols']},
 Tr:{p:{hl:'b'}},
 Bars:{p:{unit:'s'}},
 Bar:{p:{label:'s',value:'n'},need:['label','value']},
 If:{p:{test:'x'},need:['test']},
 Actions:{p:{}},
 Button:{p:{turn:'s',copy:'s',primary:'b'}},
 App:{p:{height:'n'},raw:1}};

function freeze(o) { Object.values(o).forEach(v=>{if(v && typeof v === "object") freeze(v)});return Object.freeze(o) }
freeze(GU_CAT);
// Derived alias for consumers expecting a catalog default export.
export default GU_CAT;
