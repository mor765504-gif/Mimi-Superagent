// The audio element is supplied by the host; source offsets are milliseconds.
export function createPlayer(audio) {
  if (!audio || typeof audio.currentTime !== 'number') throw Error('audio_interface_required');
  return {seek(startMs) {
    if (!Number.isSafeInteger(startMs) || startMs < 0) throw Error('invalid_source_time');
    audio.currentTime = startMs / 1000;
  }};
}
