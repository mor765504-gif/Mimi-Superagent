import { mkdtemp, rm, readFile, realpath } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

export const hash = bytes => createHash('sha256').update(bytes).digest('hex');
export const ref = (kind = 'assignment', object_id = 101) => ({site_ref:'synthetic-site', account_ref:'synthetic-account', course_id:9, kind, object_id});
export const pdf = Buffer.from('%PDF-1.4\n% synthetic test bytes only\n%%EOF\n');
export const csv = Buffer.from('synthetic,value\nrow,1\n');
export const asset = (name = 'synthetic.pdf', url = 'https://school.invalid/file/one') => ({source_ref:ref('file', new URL(url).pathname), original_name:name, url, cmid:null, module_instance_id:null});
export const response = (body = pdf, mime = 'application/pdf', extra = {}) => ({status:200, headers:{'content-type':mime, 'content-length':String(body.length)}, body, ...extra});
export function fakeTransport(routes = {}) {
  return {
    async resolveHost() { return ['93.184.216.34']; },
    async read(route, args) {
      if (route !== 'asset' || args.redirect !== 'manual' || args.credential_scope !== 'origin') throw new Error('wrong download port');
      const entry = routes[args.asset_ref.url] ?? response();
      if (entry instanceof Error) throw entry;
      const data = typeof entry === 'function' ? await entry(args) : entry;
      return {outcome:'ok', data};
    },
  };
}
export async function privateDir(t) {
  const root = await realpath(await mkdtemp(join(tmpdir(), 'g3-synthetic-')));
  t.after(() => rm(root, {recursive:true, force:true}));
  return root;
}
export async function fixture(name) { return readFile(new URL(`./fixtures/assignment/${name}`, import.meta.url), 'utf8'); }
export async function syntheticRanges({instance=true,blocked=false,mutate=html=>html,graded=false}={}) {
  const assignment=ref('course_module',71),calls=[];
  let html=await fixture(graded?'ranges-graded.html':'ranges.html');
  if(!instance)html=html.replace(' data-assignmentid="901"','').replace('<input type="hidden" name="id" value="901">','');
  html=mutate(html);
  const data={html,url:'https://school.invalid/mod/assign/view.php?id=71',cmid:71,module_instance_id:null,fetched_at:'2026-10-03T00:00:00Z'};
  const catalog={objects:[{object_ref:assignment,module_type:'assign',cmid:71,module_instance_id:null,url:data.url}],complete_within_scope:true,coverage_gaps:[],async readObject(_transport,reference,options) {
    calls.push({reference,options});assertRef(reference);
    return {outcome:'ok',data:structuredClone(data)};
  }};
  function assertRef(reference) {if(JSON.stringify(reference)!==JSON.stringify(assignment))throw Error('unexpected synthetic reference');}
  const attachment='https://school.invalid/pluginfile.php/8/mod_assign/introattachment/0/invented-brief.pdf?forcedownload=1';
  return {assignment,catalog,transport:fakeTransport({[attachment]:blocked?{status:403,headers:{},body:Buffer.from('denied')}:response()}),data,html,calls};
}
export async function syntheticCourse({blocked = true} = {}) {
  const assignment = ref();
  const section = ref('section', 22), notice = ref('forum_post', 23), folder = ref('folder', 24);
  const first = asset('synthetic-brief.pdf');
  const second = asset('synthetic-data.csv', 'https://school.invalid/file/two');
  const external = asset('synthetic-external.pdf', 'https://external.invalid/file?token=SYNTHETIC_SECRET');
  const html = await fixture('a2.html'), rubric = await fixture('rubric.html');
  const objects = [
    {object_ref:section, title:'Other section instructions', url:'https://school.invalid/section/22', relationships:[{assignment_ref:assignment, type:'context', evidence:'Assessment section explicitly identifies activity 101'}]},
    {object_ref:notice, title:'Teacher amendment', url:'https://school.invalid/post/23', relationships:[{assignment_ref:assignment, type:'activity_id', evidence:101}]},
    {object_ref:folder, title:'Materials folder', url:'https://school.invalid/folder/24', relationships:[{assignment_ref:assignment, type:'link', evidence:'https://school.invalid/folder/24'}]},
    {object_ref:ref('forum_post',99),title:'Similar A2 title',url:'https://school.invalid/post/99',relationships:[]},
  ];
  const content = new Map([
    [JSON.stringify(assignment), {html,url:'https://school.invalid/assign/101',cmid:71,module_instance_id:101,fetched_at:'2026-10-03T00:00:00Z',introattachments:[first], rubric_html:rubric, rubric_kind:'rubric', dates:{open:{value:'2026-10-01T09:00:00+08:00',source:'assignment visible dates',timezone:'Asia/Kuala_Lumpur'},due:{value:'2026-10-15T23:59:00+08:00',source:'assignment visible dates',timezone:'Asia/Kuala_Lumpur'}}, checked:{introattachments:true,rubric:true,dates:true,related:true},personal:{submission:{html:'<p>Synthetic submitted work</p>'},feedback:{html:'<p>Synthetic personal feedback</p>'}}}],
    [JSON.stringify(section), {html:'<p>Verbatim instructions in another section.</p>',url:objects[0].url,checked:{assets:true}}],
    [JSON.stringify(notice), {html:'<p>Teacher amendment: use the revised dataset.</p>',url:objects[1].url,checked:{assets:true},conflicts:[{reason:'Dataset version differs from body',source_ref:notice}]}],
    [JSON.stringify(folder), {html:'<p>Synthetic related folder</p>',url:objects[2].url,assets:blocked?[second,external]:[second],children:[],checked:{assets:true,children:true}}],
  ]);
  const catalog = {objects,complete_within_scope:true,coverage_gaps:[],async readObject(_transport, objectRef, options) {
    const data = structuredClone(content.get(JSON.stringify(objectRef)));
    if (!data) return {outcome:'unavailable',data:null};
    if (options.freshness !== 'refresh') throw new Error('freshness not propagated');
    if (!options.includePersonal) delete data.personal;
    return {outcome:'ok',data};
  }};
  const transport = fakeTransport({[first.url]:response(),[second.url]:response(csv,'text/csv'),[external.url]:{status:403,headers:{},body:Buffer.from('denied')}});
  return {assignment,catalog,transport,content,first,second,external,html,rubric};
}
