# Video Analysis Skill (`video-analysis`)

Ordinary user-callable Hermes Skill for timestamped video and transcript
analysis (`S01` / `A06`).

## Design & Reuse

- **Upstream Inheritance**: Inherits the MIT-licensed Hermes `youtube-content`
  subtitle/chapter/chunking workflow (`Copyright (c) 2025 Nous Research`,
  author `Teknium (teknium1), Hermes Agent`).
- **Storyboard / Keyframe Inspiration**: Adopts optional keyframe/storyboard
  sampling concepts from `bilibili-video-teardown` without running a daemon or
  auto-publishing to GitHub.
- **Multimodal Contracts**: Reuses `adapters/multimodal/timeline.py` (`Segment`,
  `plan_frames`, `align`, `frame_coverage`) and `adapters/capability_contracts`
  (`CapabilityResult`, `time_range` locators).
- **External Action Guard**: Enforces `check_skill_external_action_guard`
  (`deploy/mimi_cli/mimi_skill_features.py`) so `auto_send_private_github` and
  `auto_send_lark` are blocked unless explicitly confirmed by the user.

## Files

- `SKILL.md`: Hermes Tier 1/2 skill definition with MIT attribution and safety flags.
- `analyzer.py`: Subtitle parsers (`SRT`, `VTT`, `JSON`), transcript chunker,
  timeline alignment, gap reporting, external-action guard, and CLI entrypoint.
- `__init__.py`: Package exports.

## CLI Example

```bash
python -m deploy.hermes.skills.video-analysis.analyzer \
  --subtitle path/to/subtitles.vtt \
  --duration 300 \
  --frame-budget 10 \
  --max-gap 30
```
