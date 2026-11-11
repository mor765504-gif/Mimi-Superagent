import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {runFinalWorkload} from './run-final.mjs';

test('caller entry runs all six cases and rejects served source drift without browser actions',async()=>{
 const dir=await fs.mkdtemp(path.join(os.tmpdir(),'genui-final-caller-'));
 try{
  const sha256={};
  for(const file of ['frontend/index.html','frontend/web/shell/prototype.js','frontend/web/features/target_role/feature.js']){
   await fs.mkdir(path.dirname(path.join(dir,file)),{recursive:true});await fs.writeFile(path.join(dir,file),'explicit source fixture');
   sha256[file]=createHash('sha256').update('explicit source fixture').digest('hex');
  }
  const config={url:'http://127.0.0.1:12345/d/final',sourceRoot:dir,manifest:path.join(dir,'manifest.json'),outputDir:path.join(dir,'results')};
  await fs.writeFile(config.manifest,JSON.stringify({sha256}));let runs=0,drift=false;
  const evaluate=async(fn,arg)=>{
   if(arg){runs++;return {status:'PASS',scope:'caller adapter unit fixture only',...arg};}
   return {url:config.url,ready:true,source:{sha256:drift?{}:sha256}};
  };
  const result=await runFinalWorkload(config,{evaluate});assert.equal(result.length,6);assert.equal(runs,6);
  assert.equal((await fs.readdir(config.outputDir)).length,6);
  drift=true;await assert.rejects(runFinalWorkload(config,{evaluate}),/Served source origin mismatch/);assert.equal(runs,6);
 }finally{await fs.rm(dir,{recursive:true,force:true});}
});
