import { runInNewContext } from 'node:vm';
import { baseUrl, cookie, sesskey } from './helpers.mjs';

export const identityCases = [
  {name:'Monash DOM',userids:['42'],profileHrefs:['/user/profile.php?id=42'],expected:42},
  {name:'ambiguous DOM',userids:['42','43'],profileHrefs:['/user/profile.php?id=42'],expected:null},
  {name:'conflicting profile DOM',userids:['42'],profileHrefs:['/user/profile.php?id=43'],expected:null},
  {name:'unresolved DOM',userids:[],profileHrefs:[],expected:null},
  {name:'body priority DOM',bodyUserid:'42',userids:['42','43'],profileHrefs:['/user/profile.php?id=43'],expected:42},
  {name:'repeated same DOM',userids:['42','42'],profileHrefs:['/user/profile.php?id=42','/user/profile.php?id=42'],expected:42},
  {name:'multiple profiles DOM',userids:['42'],profileHrefs:['/user/profile.php?id=42','/user/profile.php?id=43'],expected:null},
  {name:'profile only DOM',userids:[],profileHrefs:['/user/profile.php?id=42'],expected:null},
  {name:'invalid ID DOM',userids:['42','bad'],profileHrefs:[],expected:null},
  {name:'cfg only DOM',userids:[],profileHrefs:[],cfgUserid:42,expected:null}
];
export function liveBrowser(sources=identityCases[0],options={}) {
  const seen={closed:false,navigations:[],newPages:0,evaluations:0};
  const element=(key,value)=>({getAttribute:name=>name===key?value:null,dataset:key==='data-userid'?{userid:value}:{}});
  const document={
    body:sources.bodyUserid===undefined?{dataset:{},getAttribute:()=>null}:element('data-userid',sources.bodyUserid),
    querySelector:()=>options.loginRequired?{}:null,
    querySelectorAll:selector=>selector==='[data-userid]'?(sources.userids??[]).map(value=>element('data-userid',value)):
      selector==='a[href]'?(sources.profileHrefs??[]).map(value=>element('href',value)):[]
  };
  let currentUrl=options.url??`${baseUrl}/my/`;
  const page={url:()=>currentUrl,goto:async url=>{seen.navigations.push(url);currentUrl=url;},evaluate:async callback=>{
    seen.evaluations++;return runInNewContext(`(${callback.toString()})()`,{document,M:{cfg:{sesskey:options.sesskey===undefined?sesskey:options.sesskey,userid:sources.cfgUserid}}});
  }};
  const context={pages:()=>[page],newPage:async()=>{seen.newPages++;return page;},cookies:async()=>options.cookies??[cookie(),cookie({name:'okta',domain:'.id.example.test'})],close:async()=>{seen.closed=true;}};
  return {page,context,seen};
}
