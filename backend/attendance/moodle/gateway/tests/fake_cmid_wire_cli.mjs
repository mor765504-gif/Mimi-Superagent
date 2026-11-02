/** Explicit offline JSONL executable, never selected by production. */
import {createInterface} from 'node:readline';
import {handleWireRequest} from '../wire_cli.mjs';
import {syntheticA2} from './fixtures/cli/cmid_a2.mjs';
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const s=await syntheticA2({module:process.env.SYNTHETIC_MODULE??'assign',lti:process.env.SYNTHETIC_LTI==='1'});
s.host.exportDir=process.env.SYNTHETIC_EXPORT_DIR;
process.stdout.write(JSON.stringify(await handleWireRequest(input,s.host))+'\n');
