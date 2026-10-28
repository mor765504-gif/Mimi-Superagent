// C-M transcript shape is owned by enterprise_contracts.py. This consumer only
// accepts references to segments actually present in the supplied transcript.
export function sourcedMinutes(transcript, entries) {
  if (!transcript || typeof transcript.transcript_id !== 'string' || !transcript.transcript_id.trim() || !Number.isInteger(transcript.revision) || transcript.revision < 1 || !Array.isArray(transcript.segments) || !Array.isArray(entries)) throw new Error('Invalid transcript or minutes');
  let previous = -1;
  for (const s of transcript.segments) {
    if (!s || typeof s.text !== 'string' || !s.text.trim() || !Number.isInteger(s.start_ms) || !Number.isInteger(s.end_ms) || s.start_ms < previous || s.end_ms < s.start_ms) throw new Error('Invalid segment');
    previous = s.start_ms;
  }
  return entries.map(entry => {
    if (!entry || typeof entry.text !== 'string' || !entry.text.trim() || !Array.isArray(entry.segmentIndexes) || !entry.segmentIndexes.length || entry.segmentIndexes.some(i => !Number.isInteger(i) || i < 0 || i >= transcript.segments.length)) throw new Error('Minutes require valid sources');
    return {text: entry.text.trim(), sources: entry.segmentIndexes.map(i => ({transcript_id: transcript.transcript_id, revision: transcript.revision, ...transcript.segments[i]}))};
  });
}
