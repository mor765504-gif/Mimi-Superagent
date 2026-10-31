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
.venv/bin/python scripts/publish.py ./片子 --slug <主题名>   # 归档 + 推 GitHub
```

产物：`video.mp4` / `meta.json` / `danmaku.txt` / `comments.txt` / `frames/` / `sheets/` / `storyboard.jpg` / `拆解.md`。

实测（2026-10-30，小Lin说《一口气搞清避税天堂的资本游戏》17′22″）：
抓片 40 s、64.5 MB（480P）、61 帧、11 张 sheet、弹幕 3600 条、一屏分镜。

## 归档（publish.py）

最后一步会把结果推 GitHub，**跑之前就该知道**：

| 项 | 说明 |
|---|---|
| 去哪 | `assisthub` 仓库 `docs/teardowns/<主题>/拆解.md` + `img/` |
| 仓库位置 | `~/Documents/Codex/assisthub`（或 `$TEARDOWN_REPO` / `--repo`） |
| 进什么 | 拆解.md + **报告里引用到的**证据图（单张 ≤500 KB，超了自动压） |
| 不进什么 | `video.mp4`、`frames/`、`sheets/`、弹幕/评论原文 |
| 顺带做 | 补四行状态头、改写图片路径、在 `docs/teardowns/README.md` 清单加一行 |
| 提交信息 | `docs(teardowns): 归档 <标题>（B 站 <BV号>）` |
| 推送失败 | 自动 fetch + rebase 重试一次；仍失败返回 2，**不阻塞交付** |

> 这份脚本与 `douyin-video-teardown/scripts/publish.py` **同源同一份**，靠 `meta.json` 自动识别平台
> （`bvid` → B 站，`aweme_id` → 抖音）。改动要同步到另一边，别只改一处。

```bash
--no-push   只本地提交        --dry-run   只打印不落盘
--repo PATH 换仓库            --slug NAME 换目录名
--summary "…" 清单里的一句话结论（不填则取「结论」第一句）
```

## 坑

见 [references/bilibili-quirks.md](references/bilibili-quirks.md)：480P 天花板、`quality` 字段骗人、
DASH 与 durl 两套、m4s 不是标准 MP4、弹幕 deflate、CC 要登录、章节接口常空、接口不吃代理。
归档侧另有五坑（push 被拒、图片超 500 KB、沙箱 `mkdir(exist_ok=True)` 抛 EEXIST、
`git reset --hard` 会吞掉脚本改动、图片正则要保留 alt 文本），写在 `SKILL.md` 的「常见坑」。

## 运行时分发

本目录是**仓库内的源**。要发布到 Hermes 运行时，仍走既有 P6 发布边界
（`core/assisthub_core/skills_release`，stage → approve → execute），不要在仓库里手工改运行时 skills 目录。
本地开发期用软链即可：`ln -s <repo>/skills/bilibili-video-teardown ~/.dsh/skills/`。
