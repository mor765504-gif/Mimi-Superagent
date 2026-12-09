const uiError=key=>Object.assign(Error(key),{meetingCopyKey:key});
// The audio element is supplied by the host; source offsets are milliseconds.
export function createPlayer(audio) {
  if (!audio || typeof audio.currentTime !== 'number') throw uiError('audio_interface_required');
  return {seek(startMs) {
    if (!Number.isSafeInteger(startMs) || startMs < 0) throw uiError('invalid_source_time');
    audio.currentTime = startMs / 1000;
  }};
}
