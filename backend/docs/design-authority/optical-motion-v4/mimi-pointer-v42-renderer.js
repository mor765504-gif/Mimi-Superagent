// SVG pointer renderer derived from the V4.1 optical palette and 48-shell model.
// q=0: circular hover point. q=1: tapered asymmetric ribbon. Same nodes throughout.
function createMimiPointer(root){
 const $=id=>root.querySelector('#'+id),NS='http://www.w3.org/2000/svg';
 const clamp=(v,a=0,b=1)=>Math.min(b,Math.max(a,v));
 const smooth=v=>{v=clamp(v);return v*v*(3-2*v)};
 const smoother=v=>{v=clamp(v);return v*v*v*(10+v*(-15+6*v))};
 const mix=(a,b,t)=>a+(b-a)*t,mixRGB=(a,b,t)=>a.map((v,i)=>mix(v,b[i],t)),rgb=a=>`rgb(${a.map(Math.round).join(',')})`;
 const defs=$('defs'),packet=$('packet');
 const create=(tag,attrs,parent)=>{const el=document.createElementNS(NS,tag);for(const [k,v] of Object.entries(attrs))el.setAttribute(k,v);parent.append(el);return el};
 const filters={};for(const [key,blur] of [['far',3.22],['near',1.28],['edge',.4]]){let f=create('filter',{id:'ptr-'+key,filterUnits:'userSpaceOnUse',x:-84,y:-32,width:168,height:64,'color-interpolation-filters':'sRGB'},defs);filters[key]=create('feGaussianBlur',{stdDeviation:blur},f)}
 const palettes={violet:{edge:[114,48,137],mid:[190,126,216],hot:[255,249,255],halo:[180,103,207],lightEdge:[106,42,128]},blue:{edge:[53,96,164],mid:[127,174,241],hot:[247,252,255],halo:[119,160,231],lightEdge:[42,82,151]}};
 const stops=[0,.14,.35,.58,.8,.94,1],beamAlpha=[0,.57,.94,1,.83,.40,0],peak=Math.pow(.5,1/1.16),N=64;
 const layers=[];
 function add(kind,radius,offset,alpha,filter,f=0){
  let id='ptr-grad-'+layers.length;
  let grad=create('linearGradient',{id,gradientUnits:'userSpaceOnUse',x1:-3.25,y1:0,x2:3.25,y2:0},defs);
  let ss=stops.map(v=>create('stop',{offset:v},grad));
  let path=create('path',{fill:`url(#${id})`,opacity:alpha},packet);if(filter)path.setAttribute('filter',`url(#ptr-${filter})`);
  let layer={kind,radius,offset,alpha,f,grad,ss,path};
  // Fixed topology: 128 cubic segments; precompute both endpoint geometries.
  function contour(q){let up=[],down=[];for(let i=0;i<=N;i++){
   let theta=Math.PI*i/N,u=(1-Math.cos(theta))/2;
   let w=Math.pow(Math.max(0,Math.sin(Math.PI*Math.pow(u,1.16))),1.06),X=112*(u-peak),Y=8.8*((2*u-1)**2-(2*peak-1)**2)+1.65;
   let asym=1+.018*Math.sin(2*Math.PI*u+.4)*Math.sin(Math.PI*u);
   let radiusDot=3.25*radius,xc=-radiusDot*Math.cos(theta),yc=radiusDot*Math.sin(theta);
   up.push([mix(xc,X,q),mix(-yc,Y+(-3.9*radius+offset)*w,q)]);
   down.push([mix(xc,X,q),mix(yc,Y+(7.2*radius+offset)*w*asym,q)]);
  }return up.concat(down.reverse().slice(1,-1))}
  function cubic(points){const out=[...points[0]],n=points.length;for(let i=0;i<n;i++){let a=points[(i+n-1)%n],b=points[i],c=points[(i+1)%n],d=points[(i+2)%n];out.push(b[0]+(c[0]-a[0])/6,b[1]+(c[1]-a[1])/6,c[0]-(d[0]-b[0])/6,c[1]-(d[1]-b[1])/6,c[0],c[1]);}return out}
  layer.a=cubic(contour(0));layer.b=cubic(contour(1));layers.push(layer);return layer;
 }
 add('far',1.55,.7,.23*.88,'far');add('near',1.2,.55,.47*.96,'near');for(let i=0;i<48;i++){let f=i/47;add('shell',1-.955*f,-1.65*f,1,null,f)}add('edge',.043,4.03,.58,'edge');
 let cfg={theme:'violet',dark:true},qLast=-1;
 function palette(theme,dark){cfg={theme,dark};let p=palettes[theme],edge=dark?p.edge:p.lightEdge;
  for(let l of layers){let f=l.f,base=l.kind==='shell'?(f<.63?mixRGB(edge,p.mid,smooth(f/.63)):mixRGB(p.mid,p.hot,smooth((f-.63)/.37))):l.kind==='edge'?mixRGB(p.mid,p.hot,.30):mixRGB(p.halo,p.mid,l.kind==='near'?.25:0);
   l.ss.forEach((s,j)=>s.setAttribute('stop-color',rgb(mixRGB(base,p.hot,l.kind==='shell'?[0,0,.07,.22,.11,0,0][j]*Math.pow(f,.6)*[0,.4,.72,1.05,.74,.4,0][j]:0))));
   l.path.setAttribute('opacity',l.kind==='far'?(dark?.23:.15)*.88:l.kind==='near'?(dark?.47:.35)*.96:l.alpha);
  }
  $('bg').setAttribute('fill',dark?'#19171e':'#f7f5f8');$('pane').setAttribute('fill',dark?'#24222b':'#fff');$('rows').setAttribute('fill',dark?'#393540':'#e9e5ee');$('btn').setAttribute('fill',dark?(theme==='violet'?'#40344b':'#283b55'):(theme==='violet'?'#ece2f1':'#e0ebfb'));$('btntext').setAttribute('fill',dark?'#e6dfec':theme==='violet'?'#744586':'#3d629a');$('divider').setAttribute('stroke',dark?'#39343e':'#ddd8e0');root.querySelectorAll('.muted').forEach(e=>e.setAttribute('fill',dark?'#aaa3b2':'#78717f'));
  qLast=-1;
 }
 function shape(q){q=clamp(q);if(Math.abs(q-qLast)<.0005)return;qLast=q;
  for(let l of layers){let a=l.a,b=l.b;const v=i=>mix(a[i],b[i],q).toFixed(3);let d=`M${v(0)} ${v(1)}`;for(let i=2;i<a.length;i+=6)d+=`C${v(i)} ${v(i+1)} ${v(i+2)} ${v(i+3)} ${v(i+4)} ${v(i+5)}`;l.path.setAttribute('d',d+'Z');
   l.grad.setAttribute('x1',mix(-3.25,-112*peak,q));l.grad.setAttribute('x2',mix(3.25,112*(1-peak),q));
   l.ss.forEach((s,j)=>s.setAttribute('stop-opacity',l.kind==='edge'?mix(0,[0,0,.07,.72,.14,0,0][j],q):mix(1,beamAlpha[j],q)));
  }filters.far.setAttribute('stdDeviation',mix(2.1,3.22,q));filters.near.setAttribute('stdDeviation',mix(.85,1.28,q));
 }
 function render(x,y,q,angle,pulse=0){q=clamp(q);shape(q);let k=1-.18*pulse,rotate=angle*180/Math.PI; $('pos').setAttribute('transform',`translate(${x} ${y}) rotate(${rotate}) scale(${k})`);$('zoom').setAttribute('transform',`translate(180 212) scale(${2.8*k})`);$('status').textContent=q>.99?'移动 · 无独立焦点':q<.01?(pulse>.03?'点击 · 光点收紧':'悬停 · 精确圆形光点'):'连续收束 / 展开';}
 palette('violet',true);render(282.5,61,0,0);return{palette,render,clamp,smooth,smoother};
}
