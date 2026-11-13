// Prepend explicit genuiDConfig with spaceId/page/url/outputDir/frozenRoot/manifest/cases.
if(typeof genuiDConfig==='undefined')throw Error('Explicit configuration required');
const config=genuiDConfig;
for(const key of ['spaceId','page','url','outputDir','frozenRoot','manifest','cases'])if(config[key]===undefined)throw Error('Missing config '+key);
const fs=await import('node:fs/promises'),path=await import('node:path'),crypto=await import('node:crypto');
const fixed=JSON.parse(await fs.readFile(config.manifest,'utf8'));
const hashes=fixed.sha256||fixed;
async function verify(){
 const mismatches=[];
 for(const [file,expected]of Object.entries(hashes)){
  const bytes=await fs.readFile(path.join(config.frozenRoot,file));
  if(crypto.createHash('sha256').update(bytes).digest('hex')!==expected)mismatches.push(file);
 }
 if(mismatches.length)throw Error('Fixed snapshot mismatch '+mismatches.join(','));
}
await verify();await fs.mkdir(config.outputDir,{recursive:true});
const task=await taskSpace(config.spaceId),page=task.page(config.page);
await page.goto(config.url);await page.waitForFunction(()=>window.genuiDIntegrated?.ready);
for(const [size,rate]of config.cases){
 await verify();
 await page.click('#status',{label:'focus visible benchmark document'});
 const foreground=await page.evaluate(()=>({visible:document.visibilityState,focused:document.hasFocus()}));
 if(foreground.visible!=='visible'||!foreground.focused)throw Error('Foreground precondition failed '+JSON.stringify(foreground));
 let result;
 try {result=await page.evaluate(({size,rate})=>window.genuiDIntegrated.run(size,rate),{size,rate});}
 catch(error){
  // Save raw evidence before another setup can discard it. Missing diagnostics is explicit.
  let raw;
  try {raw=await page.evaluate(()=>window.genuiDIntegrated.diagnostics());}
  catch(extractionError){raw={evidenceGap:String(extractionError)};}
  result={status:'FAIL',size,rate,error:String(error),raw};
 }
 result.evidence={at:new Date().toISOString(),manifest:config.manifest,url:config.url,spaceId:config.spaceId,page:config.page};
 await fs.writeFile(path.join(config.outputDir,`${size}-${rate}.json`),JSON.stringify(result,null,2));
 await verify();
 console.log({size,rate,status:result.status,eventP95:result.metrics?.eventToDOMp95,activeJobP95:result.metrics?.activeJobSumP95,stage:result.raw?.stage,error:result.error});
}
// Root retains the whole Space lifecycle.
