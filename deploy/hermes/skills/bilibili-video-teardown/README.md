# bilibili-video-teardown

把一条 B 站链接变成可读的片子：原片 + 分镜 + 关键帧放大 + 弹幕密度峰 + 一页拆解结论。

这是 `deploy/hermes/skills/` 下的**可执行型 skill**（带脚本，与 `share-intake` 这类纯提示词 skill 不同）。
`SKILL.md` 是给模型看的流程；`scripts/` 是直接能跑的落地件。

## 与 douyin-video-teardown 的差别

| | douyin | bilibili |
|---|---|---|
| 抓取方式 | 真 Chrome 拦媒体流（Argus 拦直连） | **直连 API**，不需要浏览器 |
| 播放流 | 单文件 mp4（多为 HEVC） | DASH 双轨需合并，或 durl 单文件 |
| 独有证据 | 评论区 | **弹幕**（密度峰 = 观众情绪点） |
| 字幕 | 画面内烧录 | 画面内烧录 + CC 接口（要登录） |
| 依赖 | playwright + Chrome | 只要 ffmpeg |

产物格式一致（`video.mp4 / meta.json / frames/ / sheets/ / storyboard.jpg / 拆解.md`），
所以两套 rubric 可以互看，但**判据不同**：见 `references/analysis-rubric.md`。

## 装

```bash
bash scripts/setup.sh            # 建 .venv（只有 imageio-ffmpeg）+ 体检 API 连通性
bash scripts/setup.sh --check    # 只体检
```

- **不需要** Chrome / playwright；`imageio-ffmpeg` 自带静态 ffmpeg，`scripts/ffbin.py` 自动定位。
- 想要 1080P + CC 字幕：把 `SESSDATA=xxx; bili_jct=xxx` 写进 `~/.config/bili-video-teardown/cookie`（chmod 600），之后自动认；也可 `--cookie` / `--cookie-file` / `BILI_COOKIE` 临时给。
  不设则封顶 480P，弹幕/评论不受影响。**cookie 的主要收益是字幕轨，不是分辨率。**
- `.venv/` 约 47 MB，已在 `.gitignore` 里。

## 跑

```bash
.venv/bin/python scripts/fetch.py "<链接>" --out ./片子 --comments 20
bash scripts/frames.sh ./片子/video.mp4 ./片子 auto
bash scripts/crop.sh ./片子/video.mp4 340 0 0 852 480 ./片子/c340.jpg 2
.venv/bin/python scripts/report.py ./片子
```

产物：`video.mp4` / `meta.json` / `danmaku.txt` / `comments.txt` / `frames/` / `sheets/` / `storyboard.jpg` / `拆解.md`。

实测（2026-10-30，小Lin说《一口气搞清避税天堂的资本游戏》17′22″）：
抓片 40 s、64.5 MB（480P）、61 帧、11 张 sheet、弹幕 3600 条、一屏分镜。

## 坑

见 [references/bilibili-quirks.md](references/bilibili-quirks.md)：480P 天花板、`quality` 字段骗人、
DASH 与 durl 两套、m4s 不是标准 MP4、弹幕 deflate、CC 要登录、章节接口常空、接口不吃代理。

## 运行时分发

本目录是**仓库内的源**。要发布到 Hermes 运行时，仍走既有 P6 发布边界
（`core/assisthub_core/skills_release`，stage → approve → execute），不要在仓库里手工改运行时 skills 目录。
本地开发期用软链即可：`ln -s <repo>/skills/bilibili-video-teardown ~/.dsh/skills/`。
