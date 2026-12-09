"""Unit tests for S01 / A06 video-analysis Hermes Skill."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from adapters.multimodal.timeline import Segment
from deploy.mimi_cli.mimi_skill_features import (
    check_skill_external_action_guard,
    discover_skills_tier1,
    load_skill_tier2,
    parse_skill_frontmatter,
)


REPO_ROOT = Path(__file__).resolve().parents[3]
SKILLS_ROOT = REPO_ROOT / 'deploy' / 'hermes' / 'skills'
VIDEO_SKILL_DIR = SKILLS_ROOT / 'video-analysis'
ANALYZER = importlib.import_module('deploy.hermes.skills.video-analysis.analyzer')


class VideoAnalysisSkillTests(unittest.TestCase):
    def test_skill_md_frontmatter_mit_attribution_and_no_default_publish(self):
        skill_md = VIDEO_SKILL_DIR / 'SKILL.md'
        self.assertTrue(skill_md.is_file())
        raw = skill_md.read_text(encoding='utf-8')
        meta = parse_skill_frontmatter(raw)
        self.assertEqual(meta['name'], 'video-analysis')
        self.assertIn('no_default_external_send', meta['safety_flags'])
        self.assertIn('explicit_external_action_required', meta['safety_flags'])
        self.assertIn('MIT License', raw)
        self.assertIn('Nous Research', raw)
        self.assertIn('youtube-content', raw)
        self.assertIn('disabled by default', raw.lower())

    def test_mimi_skill_features_discovery_and_tier2_load(self):
        entries = discover_skills_tier1([SKILLS_ROOT])
        by_name = {entry['name']: entry for entry in entries}
        self.assertIn('video-analysis', by_name)
        entry = by_name['video-analysis']
        self.assertEqual(entry['tier_loaded'], 1)
        self.assertTrue(entry['enabled'])
        self.assertIn('no_default_external_send', entry['safety_flags'])

        tier2 = load_skill_tier2('video-analysis', skill_roots=[SKILLS_ROOT])
        self.assertEqual(tier2['tier_loaded'], 2)
        self.assertEqual(tier2['name'], 'video-analysis')
        self.assertIn('Separate Transcript vs. Visual Evidence', tier2['instructions'])

    def test_subtitle_parsers_and_chunking(self):
        srt = (
            "1\n"
            "00:00:01,500 --> 00:00:04,000\n"
            "Hello world\n\n"
            "2\n"
            "01:02:03,000 --> 01:02:05,500\n"
            "Second line\n"
        )
        srt_rows = ANALYZER.parse_subtitles(srt, fmt='srt', language='en', is_path=False)
        self.assertEqual(len(srt_rows), 2)
        self.assertEqual(srt_rows[0]['start_s'], 1.5)
        self.assertEqual(srt_rows[0]['end_s'], 4.0)
        self.assertEqual(srt_rows[0]['timestamp'], '0:01')
        self.assertEqual(srt_rows[1]['timestamp'], '1:02:03')

        vtt = (
            "WEBVTT\n\n"
            "00:00:05.000 --> 00:00:08.000 align:start\n"
            "<c>WebVTT</c> cue\n"
        )
        vtt_rows = ANALYZER.parse_subtitles(vtt, fmt='vtt', is_path=False)
        self.assertEqual(len(vtt_rows), 1)
        self.assertEqual(vtt_rows[0]['text'], 'WebVTT cue')
        self.assertEqual(vtt_rows[0]['start_s'], 5.0)

        yt_json = json.dumps({
            'video_id': 'abc12345678',
            'language': 'en',
            'segments': [{'text': 'Intro segment', 'start': 12.0, 'duration': 3.5}],
        })
        json_rows = ANALYZER.parse_subtitles(yt_json, fmt='json', is_path=False)
        self.assertEqual(len(json_rows), 1)
        self.assertEqual(json_rows[0]['start_s'], 12.0)
        self.assertEqual(json_rows[0]['end_s'], 15.5)
        self.assertEqual(json_rows[0]['language'], 'en')

        long_segments = [
            {'start_s': float(i * 2), 'end_s': float(i * 2 + 1), 'text': f'seg{i} ' + ('x' * 990)}
            for i in range(60)
        ]
        chunks = ANALYZER.chunk_transcript(long_segments)
        self.assertGreater(len(chunks), 1)
        self.assertEqual(chunks[0]['start_s'], 0.0)
        self.assertIsNotNone(chunks[0]['start_timestamp'])

    def test_timeline_alignment_separates_transcript_and_visual_evidence(self):
        srt = (
            "1\n"
            "00:00:02,000 --> 00:00:06,000\n"
            "Speaker discusses revenue.\n\n"
            "2\n"
            "00:00:10,000 --> 00:00:15,000\n"
            "Speaker shows architecture.\n"
        )
        asr = [Segment(2.0, 6.0, 'Speaker discusses revenue.', 'asr-1')]
        frames = [
            {'t_s': 4.0, 'duration_s': 4.0, 'observation': 'Slide shows Q3 bar chart'},
            {'t_s': 12.0, 'duration_s': 4.0, 'observation': 'Architecture diagram on screen'},
        ]
        result = ANALYZER.analyze_video_skill(
            subtitle_text=srt,
            subtitle_format='srt',
            asr_segments=asr,
            visual_frames=frames,
            duration_s=20.0,
            frame_budget=4,
            max_coverage_gap_s=10.0,
        )
        self.assertEqual(result.status, 'ok')
        self.assertFalse(result.data['external_publish_default'])

        # Transcript segments and visual frames remain strictly separated.
        transcript = result.data['transcript_segments']
        visual = result.data['visual_frames']
        self.assertEqual(len(transcript['subtitles']), 2)
        self.assertEqual(len(transcript['asr']), 1)
        self.assertEqual(len(visual), 2)
        self.assertEqual(visual[0]['observation'], 'Slide shows Q3 bar chart')
        self.assertEqual(visual[0]['asr_index'], 0)
        self.assertEqual(visual[0]['locator'], {'kind': 'time_range', 'start_s': 4.0, 'end_s': 8.0})
        self.assertNotIn('observation', transcript['subtitles'][0])
        self.assertEqual(transcript['subtitles'][0]['start_s'], 2.0)
        self.assertEqual(transcript['subtitles'][0]['end_s'], 6.0)

    def test_missing_media_and_subtitles_report_gaps_without_fabrication(self):
        missing_sub = Path('/tmp/nonexistent-s01-subtitles-12345.srt')
        result = ANALYZER.analyze_video_skill(
            subtitle_path=missing_sub,
            video_path='/tmp/nonexistent-s01-video-12345.mp4',
            duration_s=60.0,
        )
        self.assertEqual(result.status, 'unavailable')
        self.assertEqual(tuple(result.data['transcript_segments']['subtitles']), ())
        self.assertEqual(tuple(result.data['transcript_segments']['asr']), ())
        self.assertEqual(result.data['transcript_segments']['full_text'], '')
        self.assertEqual(tuple(result.data['visual_frames']), ())
        self.assertIn('subtitle_file_unavailable', result.data['coverage_gaps'])
        self.assertIn('video_file_unavailable', result.data['coverage_gaps'])
        self.assertIn('visual_frames_unavailable', result.data['coverage_gaps'])
        self.assertIn('asr_unavailable', result.data['coverage_gaps'])
        self.assertIn('subtitles', result.data['unavailable'])
        self.assertIn('visual_frames', result.data['unavailable'])

    def test_external_action_guard_blocks_unconfirmed_publish(self):
        meta = ANALYZER.load_skill_metadata()
        direct_block = check_skill_external_action_guard(meta, 'auto_send_private_github', user_confirmed=False)
        self.assertEqual(direct_block['action'], 'block')

        blocked = ANALYZER.analyze_video_skill(
            subtitle_text="1\n00:00:00,000 --> 00:00:02,000\nHi\n",
            subtitle_format='srt',
            external_action='auto_send_private_github',
            user_confirmed_external=False,
        )
        self.assertEqual(blocked.status, 'needs_authorization')
        self.assertIn('explicit_external_action_required', blocked.gaps)
        self.assertEqual(blocked.data['guard']['action'], 'block')

        blocked_lark = ANALYZER.analyze_video_skill(
            subtitle_text="1\n00:00:00,000 --> 00:00:02,000\nHi\n",
            subtitle_format='srt',
            external_action='auto_send_lark',
            user_confirmed_external=False,
        )
        self.assertEqual(blocked_lark.status, 'needs_authorization')

        confirmed = ANALYZER.analyze_video_skill(
            subtitle_text="1\n00:00:00,000 --> 00:00:02,000\nHi\n",
            subtitle_format='srt',
            external_action='auto_send_private_github',
            user_confirmed_external=True,
        )
        self.assertEqual(confirmed.status, 'partial')

    def test_cli_module_execution(self):
        env = dict(os.environ, PYTHONPATH=f'{REPO_ROOT}:{REPO_ROOT / "core"}')
        with tempfile.TemporaryDirectory() as tmp:
            srt_file = Path(tmp) / 'sample.srt'
            srt_file.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\nCLI test line\n",
                encoding='utf-8',
            )
            proc = subprocess.run(
                [
                    sys.executable,
                    '-m',
                    'deploy.hermes.skills.video-analysis.analyzer',
                    '--subtitle',
                    str(srt_file),
                    '--duration',
                    '30',
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            payload = json.loads(proc.stdout)
            self.assertEqual(payload['status'], 'partial')
            self.assertEqual(payload['data']['transcript_segments']['subtitles'][0]['text'], 'CLI test line')
            self.assertEqual(payload['data']['visual_frames'], [])

            blocked_proc = subprocess.run(
                [
                    sys.executable,
                    '-m',
                    'deploy.hermes.skills.video-analysis.analyzer',
                    '--subtitle',
                    str(srt_file),
                    '--external-action',
                    'auto_send_private_github',
                ],
                cwd=str(REPO_ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(blocked_proc.returncode, 2)
            blocked_payload = json.loads(blocked_proc.stdout)
            self.assertEqual(blocked_payload['status'], 'needs_authorization')
