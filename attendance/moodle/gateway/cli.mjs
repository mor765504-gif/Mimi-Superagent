import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';
import { GatewayRequest, GatewayResult, PROTOCOL_VERSION } from './contracts.mjs';
import { createTransport } from './transport.mjs';

const safeRequestId=value=>typeof value==='string' && /^[A-Za-z0-9_.:-]{1,128}$/.test(value)?value:'invalid-request';
function failure(requestId,outcome,code) {
  return GatewayResult({protocol_version:PROTOCOL_VERSION,request_id:requestId,outcome,data:null,coverage_gaps:[],evidence:[],error:{code,message:outcome==='denied'?'Gateway request rejected':outcome==='login_required'?'Moodle login required':'Gateway operation unavailable'}});
}
/** Trusted host supplies binding; params cannot select an origin or private path. */
export async function handleRequest(input,host={}) {
  const requestId=safeRequestId(input?.request_id);
  let request;
  try {request=GatewayRequest(input);if(requestId!==request.request_id) throw Error();}
  catch {return failure(requestId,'denied','invalid_request');}
  if(request.operation!=='probe') return failure(requestId,'unavailable','operation_unavailable');
  if(Object.keys(request.params).length) return failure(requestId,'denied','invalid_probe_params');
  if(!host.authStateRef || !host.baseUrl) return failure(requestId,'login_required','auth_unavailable');
  try {
    return await createTransport({...host,policy:{...host.policy,requestId}}).read('identity',{});
  } catch {return failure(requestId,'unavailable','probe_unavailable');}
}
async function main() {
  const lines=createInterface({input:process.stdin,crlfDelay:Infinity});
  let first;
  for await (const line of lines) {first=line;break;}
  lines.close();
  let request;
  try {request=JSON.parse(first);} catch {}
  const result=await handleRequest(request,{authStateRef:process.env.MOODLE_GATEWAY_AUTH_STATE_REF,baseUrl:process.env.MOODLE_GATEWAY_BASE_URL});
  process.stdout.write(`${JSON.stringify(result)}\n`);
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) {
  main().catch(()=>process.stdout.write(`${JSON.stringify(failure('invalid-request','unavailable','cli_unavailable'))}\n`));
}
