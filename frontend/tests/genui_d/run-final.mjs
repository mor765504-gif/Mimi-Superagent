// Caller retains browser/window ownership. No navigation, activation, spaces or providers.
import fs from 'node:fs/promises';
import path from 'node:path';
import {pathToFileURL} from 'node:url';
import {createHash} from 'node:crypto';
import {requiredCases} from './final-collector.mjs';
const digest=b=>createHash('sha256').update(b).digest('hex');
export async function runFinalWorkload(config,{evaluate}){
 for(const key of ['url','sourceRoot','manifest','outputDir'])if(!config[key])throw Error('Missing caller config '+key);
 const url=new URL(config.url);if(url.hostname!=='127.0.0.1'||url.pathname!=='/d/final')throw Error('Owned loopback /d/final required');
 const bytes=await fs.readFile(config.manifest),manifest=JSON.parse(bytes),expected=manifest.sha256;
 if(!expected?.['frontend/index.html']||!expected?.['frontend/web/shell/prototype.js']||!expected?.['frontend/web/features/target_role/feature.js'])throw Error('Original source identities required');
 async function verify(){
  for(const [file,sha]of Object.entries(expected)){
   if(file.startsWith('/')||file.split('/').includes('..'))throw Error('Unsafe manifest key');
   if(digest(await fs.readFile(path.join(config.sourceRoot,file)))!==sha)throw Error('Source drift '+file);
  }
  const page=await evaluate(async()=>({url:location.href,ready:window.genuiDFinal?.ready,source:await window.genuiDFinal?.source()}));
  if(page.url!==config.url||!page.ready)throw Error('Caller must load the final fixture in its existing native page');
  const actual=page.source?.sha256;
  if(!actual||Object.keys(actual).length!==Object.keys(expected).length||Object.entries(expected).some(([p,h])=>actual[p]!==h))throw Error('Served source origin mismatch');
 }
 await fs.mkdir(config.outputDir,{recursive:true});await verify();const results=[];
 for(const [size,rate]of requiredCases){
  await verify();let result;
  try{result=await evaluate(async({size,rate})=>window.genuiDFinal.run(size,rate),{size,rate});}
  catch(error){result={status:'FAIL',size,rate,error:String(error),raw:await evaluate(()=>window.genuiDFinal.diagnostics())};}
  result.evidence={at:new Date().toISOString(),manifest_sha256:digest(bytes),url:config.url,environment:config.environment||'UNKNOWN',scope:'synthetic inputs; provider NOT_RUN'};
  await fs.writeFile(path.join(config.outputDir,`${size}-${rate}.json`),JSON.stringify(result,null,2));
  await verify();results.push({size,rate,status:result.status});
 }
 return results;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(path.resolve(process.argv[1])).href){
 const filename=process.argv[2];if(!filename)throw Error('Usage: node run-final.mjs CALLER_CONFIG.json');
 const config=JSON.parse(await fs.readFile(filename,'utf8'));
 if(!config.adapterModule)throw Error('Caller adapterModule exporting evaluate required');
 const adapter=await import(pathToFileURL(path.resolve(path.dirname(filename),config.adapterModule)));
 console.log(JSON.stringify(await runFinalWorkload(config,adapter)));
}
