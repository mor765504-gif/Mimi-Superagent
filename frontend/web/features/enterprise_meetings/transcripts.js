import {createPlayer} from './player.js';
import {translator} from '../../shared/i18n.js';
const copy={fixture:['测试数据（fixture）','Test data (fixture)'],idle:['尚未加载','Not loaded'],waiting:['处理中','Processing'],ready:['已加载','Loaded'],conflict:['版本冲突','Version conflict'],failure:['失败','Failed'],denial:['已拒绝','Denied'],unknown:['状态未知','Status unknown'],reload:['重新加载','Reload'],discard:['重新加载（放弃未保存的修改）','Reload (discard unsaved changes)'],save:['保存修订','Save revision'],segment:[n=>`片段 ${n}`,n=>`Segment ${n}`],invalid_transcript:['转录格式无效','Invalid transcript'],invalid_segment:['片段格式无效','Invalid segment'],invalid_result:['响应格式无效','Invalid response'],transcript_identity_mismatch:['转录身份不匹配','Transcript identity mismatch'],revision_mismatch:['修订版本不匹配','Revision mismatch'],not_editable:['当前不可编辑','Not editable'],invalid_edit:['编辑内容无效','Invalid edit'],segment_missing:['片段不存在','Segment not found']};

function payload(value) {
  if (!value || Object.keys(value).sort().join() !== 'revision,segments,transcript_id' ||
      typeof value.transcript_id !== 'string' || !value.transcript_id.trim() || value.transcript_id.trim() !== value.transcript_id ||
      !Number.isSafeInteger(value.revision) || value.revision < 1 || !Array.isArray(value.segments)) throw Error('invalid_transcript');
  let previous = -1;
  for (const s of value.segments) {
    if (!s || Object.keys(s).sort().join() !== 'end_ms,start_ms,text' || typeof s.text !== 'string' || !s.text.trim() ||
        !Number.isSafeInteger(s.start_ms) || !Number.isSafeInteger(s.end_ms) || s.start_ms < 0 || s.start_ms < previous || s.end_ms < s.start_ms) throw Error('invalid_segment');
    previous = s.start_ms;
  }
  return structuredClone(value);
}
function result(r, version) {
  if (!r || Object.keys(r).sort().join() !== 'outcome,payload,reason,version' || r.version !== version ||
      !['success','denial','failure','unknown','conflict'].includes(r.outcome)) throw Error('invalid_result');
  if (r.outcome === 'success') { if (r.reason !== null) throw Error('invalid_result'); return payload(r.payload); }
  if (r.payload !== null || typeof r.reason !== 'string' || !r.reason.trim()) throw Error('invalid_result');
  throw Object.assign(Error(r.reason), {outcome:r.outcome});
}
// Port: load({transcript_id}) and save({transcript_id, expected_revision, segments});
// both return C-M result envelopes. The host supplies the agreed version.
export function createTranscriptController({port, audio, version, mode, onChange = () => {}}) {
  if (!port || typeof port.load !== 'function' || typeof port.save !== 'function' || !version || !['fixture','live'].includes(mode)) throw Error('explicit_port_mode_required');
  const player = createPlayer(audio); let state = {status:'idle', transcriptId:null, transcript:null, draft:null, error:null}, disposed = false, generation = 0;
  const publish = patch => { if (!disposed) { state = {...state,...patch}; onChange(structuredClone(state), structuredClone(patch)); } };
  async function load(id) {
    if (disposed) return;
    const token = ++generation; publish({status:'waiting',transcriptId:id,transcript:null,draft:null,error:null});
    if (disposed) return;
    try { const data = result(await port.load({transcript_id:id}),version); if (data.transcript_id !== id) throw Error('transcript_identity_mismatch');
      if (token === generation) publish({status:'ready',transcript:data,draft:structuredClone(data.segments),error:null});
    } catch(e) { if (token === generation) publish({status:e.outcome || 'failure',error:e.message}); }
  }
  function edit(index,text) { if (disposed) return; if (state.status !== 'ready' && state.status !== 'conflict' && state.status !== 'failure') throw Error('not_editable');
    if (!state.draft?.[index] || typeof text !== 'string') throw Error('invalid_edit');
    const draft=structuredClone(state.draft); draft[index].text=text; publish({draft}); }
  async function save() {
    if (disposed) return;
    if (!state.transcript || !state.draft || !['ready','conflict','failure'].includes(state.status)) throw Error('not_editable');
    const original=state.transcript, segments=structuredClone(state.draft); payload({...original,segments});
    const token=++generation; publish({status:'waiting',error:null});
    if (disposed) return;
    try { const data=result(await port.save({transcript_id:original.transcript_id,expected_revision:original.revision,segments}),version);
      if (data.transcript_id !== original.transcript_id || data.revision !== original.revision+1) throw Error('revision_mismatch');
      if(token===generation) publish({status:'ready',transcript:data,draft:structuredClone(data.segments),error:null});
    } catch(e) { if(token===generation) publish({status:e.outcome || 'failure',error:e.message}); }
  }
  return {load,edit,save,seek(index){if (disposed) return; const s=state.transcript?.segments[index]; if(!s) throw Error('segment_missing'); player.seek(s.start_ms);},
    state:()=>structuredClone(state),dispose(){disposed=true;generation++;}};
}

// I-U supplies the mount point, audio and port. No implicit fixture or network client.
export function mountTranscripts({root, audio, port, version, mode, transcriptId, onRevision = () => {}, permissions}) {
  if (!root) throw Error('mount_root_required');
  if (!port || typeof port.load !== 'function' || typeof port.save !== 'function' || !version || !['fixture','live'].includes(mode) || !audio || typeof audio.currentTime !== 'number') throw Error('explicit_port_mode_required');
  const doc=root.ownerDocument, panel=doc.createElement('section'),t=translator(copy,doc); panel.className='meeting-transcripts'; let editingInput=false, refs={};
  const style=doc.createElement('link'); style.rel='stylesheet'; style.href=new URL('./transcripts.css',import.meta.url).href; doc.head.append(style); root.append(panel);
  const api=createTranscriptController({port,audio,version,mode,onChange:render});
  function updateLanguage() {
    const state=api.state();
    if(refs.fixture)refs.fixture.textContent=t('fixture');
    if(refs.status)refs.status.textContent=t(state.status)+(state.error ? ': '+t(state.error) : '');
    refs.inputs?.forEach((input,index)=>input.setAttribute('aria-label',t('segment',index+1)));
    if(refs.reload)refs.reload.textContent=t(state.draft?'discard':'reload');
    if(refs.save)refs.save.textContent=t('save');
  }
  doc.addEventListener?.('mimi:language',updateLanguage);
  function render(state, patch) {
    // Edits are already reflected by the textarea; do not replace the next click target.
    if (editingInput && Object.keys(patch).length === 1 && 'draft' in patch) return;
    onRevision(state.status==='ready' && state.transcript ? {transcript_id:state.transcript.transcript_id,revision:state.transcript.revision} : null);
    panel.replaceChildren();refs={inputs:[]};
    if (mode === 'fixture') { const label=doc.createElement('p'); refs.fixture=label; panel.append(label); }
    const status=doc.createElement('p'); status.setAttribute('role','status'); refs.status=status; panel.append(status);
    const editable=['ready','conflict','failure'].includes(state.status);
    state.draft?.forEach((segment,index)=>{const row=doc.createElement('div'); row.className='meeting-segment';
      const jump=doc.createElement('button'); jump.type='button'; jump.textContent=`${segment.start_ms} ms`; jump.addEventListener('click',()=>api.seek(index));
      const input=doc.createElement('textarea'); input.value=segment.text; input.readOnly=!editable || permissions?.save_transcript!==true; refs.inputs.push(input); input.addEventListener('input',()=>{editingInput=true; try { api.edit(index,input.value); } finally { editingInput=false; }}); row.append(jump,input); panel.append(row);});
    if(['conflict','failure','denial','unknown'].includes(state.status)){const reload=doc.createElement('button'); reload.type='button'; refs.reload=reload; reload.addEventListener('click',()=>{void api.load(state.transcriptId);}); panel.append(reload);}
    if(state.draft){const save=doc.createElement('button'); save.type='button'; refs.save=save; save.disabled=!editable || permissions?.save_transcript!==true; save.addEventListener('click',()=>{void api.save().catch(e=>{status.textContent=t(e.message);});}); panel.append(save);}
    updateLanguage();
  }
  void api.load(transcriptId); return {api,dispose(){doc.removeEventListener?.('mimi:language',updateLanguage);api.dispose();audio.pause?.();audio.removeAttribute?.('src');audio.load?.();onRevision(null);panel.remove();style.remove();}};
}
