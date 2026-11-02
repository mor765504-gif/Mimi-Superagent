/** Explicit test executable: synthetic content only, never selected by production. */
import {createInterface} from 'node:readline';
import {handleWireRequest} from '../wire_cli.mjs';
import {synthetic} from './fixtures/cli/synthetic.mjs';
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const s=synthetic();s.host.exportDir=process.env.SYNTHETIC_EXPORT_DIR;
const ajax=s.host.transport.ajax;
s.host.transport.ajax=async calls=>calls[0].methodname==='core_course_get_updates_since'?calls.map(()=>({
  protocol_version:'moodle-gateway/v1',request_id:'synthetic-updates',outcome:'ok',
  data:{instances:[]},coverage_gaps:[],evidence:[],error:null})):ajax(calls);
process.stdout.write(JSON.stringify(await handleWireRequest(input,s.host))+'\n');
