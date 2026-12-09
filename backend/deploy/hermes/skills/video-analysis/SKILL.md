---
name: video-analysis
description: "Analyze videos and transcripts into timestamped summaries, chapters, quotes, and optional storyboard/frame evidence without default external publishing."
version: 1.0.0
author: Teknium (teknium1), Hermes Agent; AssistHub S01
license: MIT
platforms: [linux, macos, windows]
triggers: [video, transcript, subtitle, youtube, bilibili, storyboard, chapters, summarize video]
safety_flags: [no_default_external_send, explicit_external_action_required]
metadata:
  hermes:
    tags: [AssistHub, Video, Transcripts, Media, Multimodal]
    related_skills: [bilibili-video-teardown]
---

# Video Analysis

Ordinary user-callable skill for timestamped video and transcript analysis.
Inherits the Hermes MIT `youtube-content` subtitle/chapter/chunking workflow and
pairs it with optional storyboard/keyframe planning inspired by
`bilibili-video-teardown`, backed by `adapters/multimodal` contracts.

## License & Attribution

This skill inherits the subtitle/transcript workflow, timestamp formatting, and
chunking strategy from Hermes Agent's `youtube-content` skill:

```text
MIT License

Copyright (c) 2025 Nous Research
Author: Teknium (teknium1), Hermes Agent

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.
```

## When to Use

Use when the user shares a video file, subtitle/transcript file (`.srt`, `.vtt`,
`.json`), or video link and asks to:

- Summarize the video with preserved source timestamps (`MM:SS` / `H:MM:SS`)
- Extract timestamped chapters, chapter summaries, notable quotes, threads, or blog posts
- Plan or align optional storyboard/keyframe observations alongside transcript evidence

## Strict Evidence Rules

1. **Preserve Source Timestamps**: Every transcript segment and visual frame
   observation keeps its `start_s` / `end_s` (or `t_s`) locator and formatted
   timestamp. Never invent or shift timestamps.
2. **Separate Transcript vs. Visual Evidence**:
   - `transcript_segments` (subtitles / ASR) record what was spoken or captioned.
   - `visual_frames` (storyboard / keyframe observations) record what was
     actually seen in inspected frames.
   - Keep these two evidence layers strictly separate; never present subtitle
     claims as visual confirmation or vice versa.
3. **Never Fabricate Missing Media or Transcripts**:
   - If subtitles, ASR audio, or visual frames are unavailable or uninspected,
     explicitly report `coverage_gaps` and `unavailable` modalities.
   - Never guess video contents when media/subtitles cannot be read.
4. **No Default External Publishing**:
   - Automatic publishing to private GitHub (`auto_send_private_github`) or
     Lark (`auto_send_lark`) is **disabled by default** and blocked by
     `check_skill_external_action_guard`.
   - External publishing is permitted **only** when the user explicitly confirms
     the external action in the current request.

## Workflow

1. **Acquire / Parse Transcript**: Load local `.srt`, `.vtt`, or `.json`
   subtitles/transcripts (or host-supplied ASR `Segment`s) with timestamps.
2. **Validate**: Confirm non-empty transcript and expected language. If missing
   or empty, report `subtitles_unavailable` / `asr_unavailable` rather than
   fabricating content.
3. **Chunk if Needed**: If total transcript text exceeds ~50,000 characters,
   split into overlapping ~40,000-character chunks with ~2,000-character overlap
   while preserving timestamp bounds before summarizing and merging.
4. **Optional Storyboard / Frame Alignment**: When video duration or inspected
   frames are available, plan sampling timestamps via `plan_frames` and align
   `transcript_segments` with `visual_frames` via `align`, recording any
   `uncovered_ranges` or `coverage_gaps`.
5. **Transform & Verify**: Produce the requested output format (`chapters`,
   `summary`, `chapter_summaries`, `thread`, `blog`, `quotes`, or structured
   JSON) and verify timestamps and modality separation before presenting.

## CLI Usage

```bash
python -m deploy.hermes.skills.video-analysis.analyzer \
  --subtitle /path/to/captions.srt \
  --duration 120.0 \
  --output-format chapters
```
