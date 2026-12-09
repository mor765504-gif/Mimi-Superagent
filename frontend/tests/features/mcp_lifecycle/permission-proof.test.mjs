import test from 'node:test';import assert from 'node:assert/strict';import {startEnterpriseProducer} from '../../../web/shell/enterprise.js';
test('configured availability without current permission proof denies before financial HTTP',async()=>{
 const doc={createElement:()=>({dataset:{},append(){},setAttribute(){},remove(){}}),defaultView:{sessionStorage:{getItem(){return null},setItem(){},removeItem(){}}}};let config,reads=0;
 const ctx={root:{ownerDocument:doc,append(){}},on(){return()=>{}},emit(name,value){if(value?.id==='enterprise_finance')config=value.config},async http(path){if(path.includes('/enterprise_access/context'))return {version:'enterprise-context/1',session_id:'s',principal_id:'p',customer_id:'c',capabilities:{finance:'available',meetings:'unconfigured',browser:'unconfigured'},operations:{list_materials:'available'}};reads++;return {}}};
 const stop=startEnterpriseProducer(ctx);await new Promise(r=>setImmediate(r));await assert.rejects(config.materials.list(),/denied/);assert.equal(reads,0);stop();
});
