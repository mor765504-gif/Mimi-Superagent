// Actual wire/transport/storage implementation, synthetic HTTP only.
import {createInterface} from 'node:readline';
import {handleWireRequest} from '../../wire_cli.mjs';
import {resourceHost} from './resource_host.mjs';
const lines=createInterface({input:process.stdin,crlfDelay:Infinity});let input;
for await(const line of lines){input=JSON.parse(line);break;}lines.close();
const {host}=resourceHost({authStateRef:process.env.SYNTHETIC_AUTH_REF,exportDir:process.env.SYNTHETIC_EXPORT_DIR,
  mode:process.env.SYNTHETIC_RESOURCE_MODE??'redirect',bytes:Buffer.from(process.env.SYNTHETIC_PDF_B64,'base64'),mime:process.env.SYNTHETIC_MIME??'application/pdf'});
process.stdout.write(JSON.stringify(await handleWireRequest(input,host))+'\n');
