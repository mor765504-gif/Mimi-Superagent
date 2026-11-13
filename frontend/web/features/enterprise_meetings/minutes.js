const uiError=key=>Object.assign(new Error(key),{meetingCopyKey:key});
// C-M transcript shape is owned by enterprise_contracts.py. This consumer only
// accepts references to segments actually present in the supplied transcript.
export function sourcedMinutes(transcript, entries) {
  const fields = (value, names) => value && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).length === names.length && names.every(k => Object.hasOwn(value, k));
  if (!fields(transcript, ['transcript_id', 'revision', 'segments']) || typeof transcript.transcript_id !== 'string' || !transcript.transcript_id.trim() || !Number.isInteger(transcript.revision) || transcript.revision < 1 || !Array.isArray(transcript.segments) || !Array.isArray(entries)) throw uiError('Invalid transcript or minutes');
  let previous = -1;
  for (const s of transcript.segments) {
    if (!fields(s, ['text', 'start_ms', 'end_ms']) || typeof s.text !== 'string' || !s.text.trim() || !Number.isInteger(s.start_ms) || !Number.isInteger(s.end_ms) || s.start_ms < previous || s.end_ms < s.start_ms) throw uiError('Invalid segment');
    previous = s.start_ms;
  }
  return entries.map(entry => {
    if (!entry || typeof entry.text !== 'string' || !entry.text.trim() || !Array.isArray(entry.segmentIndexes) || !entry.segmentIndexes.length || entry.segmentIndexes.some(i => !Number.isInteger(i) || i < 0 || i >= transcript.segments.length)) throw uiError('Minutes require valid sources');
    return {text: entry.text.trim(), sources: entry.segmentIndexes.map(i => { const {text, start_ms, end_ms} = transcript.segments[i]; return {transcript_id: transcript.transcript_id, revision: transcript.revision, text, start_ms, end_ms}; })};
  });
}
