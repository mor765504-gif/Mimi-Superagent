// Python regression driver: exercise real storage with only synthetic transport.
import { bindPrivateStaging, fetchAsset, storeWebSnapshot } from '../files.mjs';
import { asset, response, fakeTransport, ref } from './assignment_fakes.mjs';
import { stagedNameCases } from './staged_name_cases.mjs';

const staging = await bindPrivateStaging(process.argv[2]);
const results = [];
for (const [index, {name, rejected, mime='application/pdf'}] of stagedNameCases.entries()) {
  if (rejected) continue; // Existing original-name policy rejects control characters.
  const bytes = Buffer.from(`%PDF-1.4\n% synthetic staged-name case ${index}\n%%EOF\n`);
  const transport = fakeTransport({'https://school.invalid/file/one':response(bytes,mime)});
  const evidence = await fetchAsset(transport,asset(name),{},staging);
  results.push({name,evidence,content:bytes.toString('base64')});
}
const html = '<p>Synthetic snapshot</p>';
results.push({name:null,evidence:await storeWebSnapshot(staging,{source_ref:ref()},html),
  content:Buffer.from(html).toString('base64')});
process.stdout.write(JSON.stringify(results)+'\n');
