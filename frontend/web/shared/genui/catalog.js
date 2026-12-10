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

export const V2_GENUI_EXTENSION_VERSION = "mimi-ui-ext/v2-1";

export const V2_GENUI_TAGS = freeze({
 Icon:{p:{name:'s',size:'n',tone:['plain','ok','warn','error','accent'],label:'s'},need:['name'],d:'Render built-in Lucide SVG icon'},
 Diagram:{p:{kind:['flowchart','sequence','timeline'],direction:['LR','TD'],title:'s',nodes:'s',edges:'s'},d:'Render declarative node/edge diagram as crisp SVG'},
 Svg:{p:{viewBox:'s',width:'n',height:'n',title:'s'},raw:1,d:'Render strictly sanitized restricted inline SVG graphic'},
 Math:{p:{display:'b',expr:'s',label:'s'},d:'Render mathematical formula with local KaTeX-compatible markup'},
 Code:{p:{lang:'s',title:'s',copy:'b'},raw:1,d:'Render syntax-highlighted code block'},
 Map:{p:{title:'s',lat:'n',lng:'n',zoom:'n',height:'n',markers:'s',route:'s'},d:'Render geographic map with pins/route and native iOS MapKit metadata'},
 Stop:{p:{title:'s',time:'s',eta:'s',address:'s',lat:'n',lng:'n',kind:['origin','waypoint','destination','transit'],status:'s',note:'s'},need:['title'],d:'Render itinerary or transit stop waypoint card'},
 ActionCard:{p:{title:'s',sub:'s',icon:'s',tone:['plain','ok','warn','accent'],prompt:'s',cta:'s',primary:'b'},need:['title'],d:'Interactive app-layer card emitting verified sendPrompt action'},
 ChoiceChips:{p:{name:'id',label:'s',options:'s',value:'s',send_prompt:'b'},need:['name','options'],d:'Compact interactive chip selector'},
 StepTracker:{p:{title:'s',current:'n',steps:'s'},need:['steps'],d:'Multi-step workflow progress strip'},
 Chart:{p:{type:['bar','line','hbar'],kind:['bar','line','hbar'],title:'s',sub:'s',unit:'s',height:'n',min:'n',max:'n'}},
 Point:{p:{label:'s',x:'s',name:'s',value:'n',y:'n',tone:['plain','ok','warn']}},
 Series:{p:{name:'s',label:'s',tone:['plain','ok','warn']}},
});

export const SEMANTIC_CATALOG_DOCS = freeze({
 Card:{d:'Primary container card (nested cards auto-flatten)',req:[]},
 Stat:{d:'Single KPI metric tile',req:['label','value']},
 Chart:{d:'D3-scaled bar/line/hbar chart with nice ticks and 8-hue palette',req:[]},
 Table:{d:'Structured tabular comparison (pipe-delimited cols and Tr rows)',req:['cols']},
 Icon:{d:'Built-in Lucide SVG icon',req:['name']},
 Diagram:{d:'Declarative flowchart/sequence/timeline SVG diagram',req:[]},
 Svg:{d:'Strictly sanitized inline SVG canvas',req:[]},
 Math:{d:'Local math/KaTeX formula block',req:[]},
 Code:{d:'Syntax-highlighted code block',req:[]},
 Map:{d:'Interactive map with markers/route + native MapKit descriptor',req:[]},
 Stop:{d:'Transit or itinerary stop card',req:['title']},
 ActionCard:{d:'App-layer card with verified sendPrompt action button',req:['title']},
 ChoiceChips:{d:'Compact interactive option chips',req:['name','options']},
 StepTracker:{d:'Multi-step progress indicator',req:['steps']},
});

export const GU_EXTENDED_CAT = freeze({
 ...GU_CAT,
 ...V2_GENUI_TAGS,
});
// Derived alias for consumers expecting a catalog default export.
export default GU_CAT;
