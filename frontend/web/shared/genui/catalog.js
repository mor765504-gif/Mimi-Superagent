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
 App:{p:{height:'n'},raw:1},
 // VNext16 additive tags (SEAM-V16 S3.1)
 Image:{p:{ref:'s',src:'s',thumb:'s',alt:'s',caption:'s',source_ref:'s',source_url:'s',title:'s',width:'n',height:'n',aspect:'s',align:['inline','center','full']},need:['ref']},
 MediaList:{p:{title:'s'}},
 MediaItem:{p:{ref:'s',src:'s',thumb:'s',title:'s',caption:'s',source:'s',source_ref:'s',source_url:'s',category:'s',width:'n',height:'n'},need:['ref']},
 Gallery:{p:{layout:['grid','carousel'],cols:'n',title:'s'}},
 Cite:{p:{ref:'s',label:'s',scope:'s'},need:['ref']},
 Sources:{p:{title:'s',refs:'s'}},
 Artifact:{p:{ref:'s',material_id:'s',name:'s',mime:'s',status:'s',version:'s',bytes:'n',preview_url:'s'},need:['name']},
 GithubCard:{p:{kind:['repo','pr','check','issue'],title:'s',repo:'s',number:'s',status:'s',branch:'s',url:'s',source_ref:'s',image_ref:'s',summary:'s'},need:['title']},
 ToolCard:{p:{template:'s',title:'s',status:'s',ref:'s',data:'s',action:'s'},need:['template','title']}};

function freeze(o) { Object.values(o).forEach(v=>{if(v && typeof v === "object") freeze(v)});return Object.freeze(o) }
freeze(GU_CAT);

// Bounded V17M incremental extension catalog (SEAM-V17M S5).
// Kept separate from the 25-tag GU_CAT base export so existing U13/U26 catalog
// digests and CATALOG_VERSION="mimi-ui/1" remain 100% compatible.
export const V17M_EXTENSION_VERSION = "mimi-ui-ext/v17m-1";

export const GENUI_BUDGETS = Object.freeze({
 maxNodes: 400,
 maxDepth: 14,
 maxExpressions: 120,
 maxExprLength: 256,
 maxExprTokens: 64,
 maxChartPoints: 64,
 maxDataListItems: 100,
 maxTabs: 12,
 maxTextInputLength: 4000,
});

export const V17M_EXTENSION_TAGS = freeze({
 Grid:{p:{cols:'n',gap:'s',title:'s',min_width:'n'}},
 Tabs:{p:{name:'id',label:'s',title:'s',active:'s',value:'s',default:'s'}},
 Tab:{p:{id:'s',value:'s',name:'s',label:'s',title:'s'}},
 TabPanel:{p:{id:'s',value:'s',name:'s',label:'s',title:'s'}},
 Fold:{p:{name:'id',title:'s',label:'s',summary:'s',open:'b',expanded:'b'}},
 TextInput:{p:{name:'id',label:'s',value:'s',default:'s',placeholder:'s',max_length:'n',multiline:'b',rows:'n',required:'b',hint:'s'},need:['name']},
 NumberInput:{p:{name:'id',label:'s',value:'n',default:'n',min:'n',max:'n',step:'n',unit:'s',placeholder:'s',required:'b',hint:'s'},need:['name']},
 DataList:{p:{title:'s',items:'s',empty:'s',status:['ready','loading','empty','failed','error','unverified','unavailable'],dense:'b',layout:['list','kv','grid']}},
 DataItem:{p:{label:'s',key:'s',title:'s',value:'s',sub:'s',meta:'s',status:'s',tone:['plain','ok','warn','error'],url:'s'}},
 Chart:{p:{type:['bar','line','hbar'],kind:['bar','line','hbar'],title:'s',sub:'s',unit:'s',data:'s',points:'s',series:'s',status:['ready','loading','empty','failed','error','unverified','unavailable'],empty:'s',error:'s',height:'n',min:'n',max:'n'}},
 Series:{p:{name:'s',label:'s',tone:['plain','ok','warn']}},
 Point:{p:{label:'s',x:'s',name:'s',value:'n',y:'n',tone:['plain','ok','warn']}},
});

import {
  COMMERCE_PAYMENT_EXTENSION_VERSION,
  COMMERCE_PAYMENT_TAGS,
} from './templates/commerce-payment.js';
import {
  LIFE_APPLE_CLOUD_EXTENSION_VERSION,
  LIFE_APPLE_CLOUD_TAGS,
} from './templates/life-apple-cloud.js';

export const V18_COMMERCE_EXTENSION_VERSION = COMMERCE_PAYMENT_EXTENSION_VERSION;
export const V18_COMMERCE_TAGS = COMMERCE_PAYMENT_TAGS;
export const V18_LIFE_APPLE_CLOUD_EXTENSION_VERSION = LIFE_APPLE_CLOUD_EXTENSION_VERSION;
export const V18_LIFE_APPLE_CLOUD_TAGS = LIFE_APPLE_CLOUD_TAGS;

export const V2_GENUI_EXTENSION_VERSION = "mimi-ui-ext/v2-1";

export const V2_GENUI_TAGS = freeze({
 Icon:{p:{name:'s',size:'n',tone:['plain','ok','warn','error','accent'],label:'s'},need:['name'],d:'Render built-in Lucide SVG icon'},
 Diagram:{p:{kind:['flowchart','sequence','timeline'],direction:['LR','TD'],title:'s',nodes:'s',edges:'s'},d:'Render declarative flowchart, sequence, or timeline SVG diagram'},
 Svg:{p:{viewBox:'s',width:'n',height:'n',title:'s'},raw:1,d:'Render strictly sanitized restricted inline SVG graphic'},
 Math:{p:{display:'b',expr:'s',label:'s'},d:'Render structured mathematical formula block'},
 Code:{p:{lang:'s',title:'s',copy:'b'},raw:1,d:'Render formatted code block with optional copy action'},
 Map:{p:{title:'s',lat:'n',lng:'n',zoom:'n',height:'n',markers:'s'},d:'Render geographic map with pins/route and native iOS MapKit metadata'},
 Stop:{p:{title:'s',time:'s',eta:'s',address:'s',lat:'n',lng:'n',kind:['origin','waypoint','destination','transit'],status:'s',note:'s'},need:['title'],d:'Render itinerary or transit stop waypoint card'},
 ActionCard:{p:{title:'s',sub:'s',icon:'s',tone:['plain','ok','warn','accent'],prompt:'s',cta:'s',primary:'b'},need:['title'],d:'Interactive app-layer card emitting verified sendPrompt action'},
 ChoiceChips:{p:{name:'id',label:'s',options:'s',value:'s'},need:['name','options'],d:'Compact interactive chip selector'},
 StepTracker:{p:{title:'s',current:'n',steps:'s'},need:['steps'],d:'Multi-step workflow progress strip'},
});

export const SEMANTIC_CATALOG_DOCS = freeze({
 Card:{d:'Primary container card (nested cards auto-flatten)',req:[]},
 Stat:{d:'Single KPI metric tile',req:['label','value']},
 Chart:{d:'D3-scaled bar/line/hbar chart with nice ticks and 8-hue palette',req:[]},
 Table:{d:'Structured tabular comparison (pipe-delimited cols and Tr rows)',req:['cols']},
 Icon:{d:'Built-in Lucide SVG icon',req:['name']},
 Diagram:{d:'Declarative flowchart/sequence/timeline SVG diagram',req:[]},
 Svg:{d:'Strictly sanitized inline SVG canvas',req:[]},
 Math:{d:'Structured math formula block',req:[]},
 Code:{d:'Formatted code block',req:[]},
 Map:{d:'Interactive map with markers/route + native MapKit descriptor',req:[]},
 Stop:{d:'Transit or itinerary stop card',req:['title']},
 ActionCard:{d:'App-layer card with verified sendPrompt action button',req:['title']},
 ChoiceChips:{d:'Compact interactive option chips',req:['name','options']},
 StepTracker:{d:'Multi-step progress indicator',req:['steps']},
});

export const GU_EXTENDED_CAT = freeze({
  ...GU_CAT,
  ...V17M_EXTENSION_TAGS,
  ...V2_GENUI_TAGS,
  ...V18_COMMERCE_TAGS,
  ...V18_LIFE_APPLE_CLOUD_TAGS,
});
// Derived alias for consumers expecting a catalog default export.
export default GU_CAT;
