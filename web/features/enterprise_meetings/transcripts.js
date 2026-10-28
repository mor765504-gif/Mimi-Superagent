import {createPlayer} from './player.js';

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
  const player = createPlayer(audio); let state = {status:'idle', transcript:null, draft:null, error:null}, disposed = false, generation = 0;
  const publish = patch => { if (!disposed) { state = {...state,...patch}; onChange(structuredClone(state)); } };
  async function load(id) {
    const token = ++generation; publish({status:'waiting',error:null});
    try { const data = result(await port.load({transcript_id:id}),version); if (data.transcript_id !== id) throw Error('transcript_identity_mismatch');
      if (token === generation) publish({status:'ready',transcript:data,draft:structuredClone(data.segments),error:null});
    } catch(e) { if (token === generation) publish({status:e.outcome || 'failure',error:e.message}); }
  }
  function edit(index,text) { if (state.status !== 'ready' && state.status !== 'conflict' && state.status !== 'failure') throw Error('not_editable');
    if (!state.draft?.[index] || typeof text !== 'string') throw Error('invalid_edit');
    const draft=structuredClone(state.draft); draft[index].text=text; publish({draft}); }
  async function save() {
    if (!state.transcript || !state.draft || !['ready','conflict','failure'].includes(state.status)) throw Error('not_editable');
    const original=state.transcript, segments=structuredClone(state.draft); payload({...original,segments});
    const token=++generation; publish({status:'waiting',error:null});
    try { const data=result(await port.save({transcript_id:original.transcript_id,expected_revision:original.revision,segments}),version);
      if (data.transcript_id !== original.transcript_id || data.revision !== original.revision+1) throw Error('revision_mismatch');
      if(token===generation) publish({status:'ready',transcript:data,draft:structuredClone(data.segments),error:null});
    } catch(e) { if(token===generation) publish({status:e.outcome || 'failure',error:e.message}); }
  }
  return {load,edit,save,seek(index){const s=state.transcript?.segments[index]; if(!s) throw Error('segment_missing'); player.seek(s.start_ms);},
    state:()=>structuredClone(state),dispose(){disposed=true;generation++;}};
}

// I-U supplies the mount point, audio and port. No implicit fixture or network client.
export function mountTranscripts({root, audio, port, version, mode, transcriptId}) {
  if (!root) throw Error('mount_root_required');
  if (!port || typeof port.load !== 'function' || typeof port.save !== 'function' || !version || !['fixture','live'].includes(mode) || !audio || typeof audio.currentTime !== 'number') throw Error('explicit_port_mode_required');
  const doc=root.ownerDocument, panel=doc.createElement('section'); panel.className='meeting-transcripts';
  const style=doc.createElement('link'); style.rel='stylesheet'; style.href=new URL('./transcripts.css',import.meta.url).href; doc.head.append(style); root.append(panel);
  const api=createTranscriptController({port,audio,version,mode,onChange:render});
  function render(state) {
    panel.replaceChildren(); const status=doc.createElement('p'); status.setAttribute('role','status'); status.textContent=state.status+(state.error ? ': '+state.error : ''); panel.append(status);
    state.draft?.forEach((segment,index)=>{const row=doc.createElement('div'); row.className='meeting-segment';
      const jump=doc.createElement('button'); jump.type='button'; jump.textContent=`${segment.start_ms} ms`; jump.addEventListener('click',()=>api.seek(index));
      const input=doc.createElement('textarea'); input.value=segment.text; input.disabled=state.status==='waiting'; input.setAttribute('aria-label',`片段 ${index+1}`); input.addEventListener('change',()=>api.edit(index,input.value)); row.append(jump,input); panel.append(row);});
    if(state.status==='conflict'){const reload=doc.createElement('button'); reload.type='button'; reload.textContent='重新加载（放弃未保存的修改）'; reload.addEventListener('click',()=>{void api.load(transcriptId);}); panel.append(reload);}
    if(state.draft){const save=doc.createElement('button'); save.type='button'; save.textContent='保存修订'; save.disabled=state.status==='waiting'; save.addEventListener('click',()=>{void api.save().catch(e=>{status.textContent=e.message;});}); panel.append(save);}
  }
  void api.load(transcriptId); return {api,dispose(){api.dispose();panel.remove();style.remove();}};
}
