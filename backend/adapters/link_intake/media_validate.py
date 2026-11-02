"""Validate local acquired bytes, never fetch URLs or infer source completeness."""
import hashlib
import json
import math
import os
from pathlib import Path
import stat
import subprocess
import time

from .fetch import fingerprint

MAX_BYTES = 95 * 1024 * 1024


class MediaValidationError(ValueError):
    pass


def validate_source_dimensions(artifact,expectations):
    if artifact['kind']!='image':return
    for dimension in ('width','height'):
        expected=expectations.get('expected_'+dimension)
        if expected is not None and artifact.get(dimension)!=expected:
            raise MediaValidationError('image_dimensions_mismatch')


def remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise MediaValidationError('timeout')
    return value


def _run(command, deadline):
    remaining(deadline)
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE)
    try:
        try:
            out, _ = process.communicate(timeout=remaining(deadline))
        except subprocess.TimeoutExpired:
            raise MediaValidationError('timeout') from None
        if process.returncode:
            raise MediaValidationError('decode_failed')
        if len(out) > 65536:
            raise MediaValidationError('probe_invalid')
        remaining(deadline)
        return out
    finally:
        # Stay in the worker group so its outer kill covers these processes.
        # ffmpeg/ffprobe do not spawn child programs; direct host calls kill this child.
        if process.poll() is None:process.kill()
        process.wait()
        process.stdout.close(); process.stderr.close()


def validate_media(path, *, kind, deadline, audio_expected=None,
                   expected_duration=None, ffmpeg='/usr/bin/ffmpeg', ffprobe='/usr/bin/ffprobe', max_bytes=MAX_BYTES):
    """Probe AND fully decode the same bytes, with one host absolute deadline.

    A successfully decoded silent file does not establish that its source was
    silent. audio_expected stays None until grounded source evidence exists.
    """
    remaining(deadline)
    if audio_expected is not None and type(audio_expected) is not bool:
        raise MediaValidationError('audio_expectation_invalid')
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        before = os.fstat(fd)
        if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= max_bytes:
            raise MediaValidationError('media_too_large')
        identity = fingerprint(before)
        digest = hashlib.sha256()
        while True:
            remaining(deadline)
            data = os.read(fd, 65536)
            if not data: break
            digest.update(data)
        result = dict(kind=kind, bytes=before.st_size, sha256=digest.hexdigest(),
                      audio_expected=audio_expected, audio_observed=None)
        if kind == 'image':
            from PIL import Image, UnidentifiedImageError
            try:
                with os.fdopen(os.dup(fd), 'rb') as stream:
                    stream.seek(0)
                    with Image.open(stream) as image:
                        width, height = image.size
                        if width * height > 25000000 or getattr(image, 'n_frames', 1) > 100:
                            raise MediaValidationError('image_too_large')
                        mime = Image.MIME.get(image.format)
                        if mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif'):
                            raise MediaValidationError('representation_mismatch')
                        for frame in range(getattr(image, 'n_frames', 1)):
                            remaining(deadline); image.seek(frame); image.load()
                        result.update(mime=mime, width=width, height=height, streams=[])
            except (UnidentifiedImageError, OSError, ValueError) as exc:
                if isinstance(exc, MediaValidationError): raise
                raise MediaValidationError('decode_failed') from None
        elif kind in ('video', 'audio'):
            raw = _run([ffprobe, '-v', 'error', '-protocol_whitelist', 'file,pipe',
                        '-show_entries', 'format=duration,format_name:stream=codec_type,codec_name,width,height,duration',
                        '-of', 'json', str(path)], deadline)
            try:
                value = json.loads(raw)
                streams = value['streams']
                duration = float(value['format']['duration'])
                if not math.isfinite(duration) or duration <= 0:
                    raise ValueError()
                if not any(s.get('codec_type') == kind for s in streams):
                    raise MediaValidationError('representation_mismatch')
                has_audio = any(s.get('codec_type') == 'audio' for s in streams)
                expected_duration=(float(expected_duration) if type(expected_duration) in (int,float)
                    and math.isfinite(expected_duration) and expected_duration>0 else None)
                if expected_duration is not None and abs(duration-expected_duration)>max(2,expected_duration*.05):
                    raise MediaValidationError('duration_mismatch')
                result.update(streams=streams,duration=duration,expected_duration=expected_duration,audio_observed=has_audio)
                if kind == 'video' and audio_expected is True and not has_audio:
                    raise MediaValidationError('audio_missing')
                format_name=value['format'].get('format_name','')
                if kind=='video' and 'mp4' not in format_name.split(','):
                    raise MediaValidationError('representation_mismatch')
                result['mime'] = ('video/mp4' if kind=='video' else
                                  'audio/mpeg' if 'mp3' in format_name.split(',') else
                                  'audio/mp4' if 'mp4' in format_name.split(',') else None)
                if result['mime'] is None: raise MediaValidationError('representation_mismatch')
            except (KeyError, TypeError, ValueError) as exc:
                if isinstance(exc, MediaValidationError): raise
                raise MediaValidationError('probe_invalid') from None
            maps = ['-map', '0:v:0', '-map', '0:a?'] if kind=='video' else ['-map', '0:a:0']
            _run([ffmpeg, '-nostdin', '-v', 'error', '-xerror', '-protocol_whitelist', 'file,pipe',
                  '-i', str(path), *maps, '-f', 'null', '-'], deadline)
        else:
            raise MediaValidationError('representation_mismatch')
        remaining(deadline)
        if fingerprint(os.fstat(fd)) != identity or fingerprint(path.lstat()) != identity:
            raise MediaValidationError('staged_file_changed')
        result['decode_status'] = 'ok'
        return result
    finally:
        os.close(fd)


def completeness(manifest):
    """Pure hook: count only validated originals, keep unknown expectations null.

    expected: {text,media,attachments: nonnegative int|null}; artifacts: list of
    {axis,role,kind,bytes,sha256,decode_status}. Covers/previews never satisfy
    required original media. Caller owns source expectations, delivery and Core.
    """
    result = {}
    for axis in ('text', 'media', 'attachments'):
        expected = manifest.get('expected', {}).get(axis)
        if expected is not None and (type(expected) is not int or expected < 0):
            raise ValueError('expected_count_invalid')
        artifacts = [a for a in manifest.get('artifacts', []) if a.get('axis') == axis
                     and a.get('role') == 'original' and a.get('decode_status') == 'ok'
                     and type(a.get('bytes')) is int and a['bytes'] > 0
                     and isinstance(a.get('sha256'), str) and len(a['sha256']) == 64]
        observed=len(artifacts)
        reasons = list(manifest.get('missing_reasons', {}).get(axis, []))
        status = ('unknown' if expected is None else
                  'complete' if observed == expected and not reasons else 'partial')
        if axis=='media' and any(a.get('kind')=='video' for a in artifacts):
            if manifest.get('audio_expected') is True and manifest.get('audio_observed') is not True:
                status='partial'; reasons.append('audio_missing')
            elif manifest.get('audio_expected') is None and manifest.get('audio_observed') is not True:
                status='unknown' if status=='complete' else status; reasons.append('source_audio_unknown')
        result[axis]=dict(status=status,expected=expected,observed=observed)
        result.setdefault('missing_reasons',[]).extend(reasons)
    result.update(requested_scope='media',required=['media'],
                  source_snapshot_sha256=manifest.get('source_snapshot_sha256'))
    result['missing_reasons']=list(dict.fromkeys(result['missing_reasons']))
    return result
