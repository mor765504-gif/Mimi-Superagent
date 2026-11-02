---
name: bilibili-video-teardown
description: B 站视频链接 → 原片 + 抽帧分镜 + 弹幕/评论/字幕三层证据 + 八问拆解，跑完自动归档到 assisthub 仓库并推 GitHub。用于"帮我拆一下这个视频/这条 B 站视频讲了什么、靠不靠谱、结构怎么写的"。Bilibili link → download, keyframes, storyboard, danmaku peaks, claim-vs-evidence teardown, auto-publish to GitHub.
version: 1.0.0
metadata:
  hermes:
    tags: [AssistHub, bilibili, video, teardown, frames, danmaku]
---

# B 站视频抽帧拆解

把一条 B 站链接变成"可读的片子 + 可核查的证据"：原片、分镜、关键帧放大、弹幕密度峰、评论原话、一页结论。

适用：`BVxxxx`、`av123`、`b23.tv` 短链、`www.bilibili.com/video/...`（含分P `?p=2`）。
不适用：需要大会员/付费的课程、仅粉丝可见、直播回放（会明确报错，不要硬猜内容）。

与 `douyin-video-teardown` 的关系：同一套产物格式（`video.mp4 / frames / sheets / storyboard.jpg / 拆解.md`），
但**抓取层完全不同**——B 站接口是开放的，不需要浏览器；反过来多了**弹幕**这一层独有证据。

## ⚠ 用前须知：跑完会推 GitHub

**这个 skill 的最后一步是自动归档到 GitHub，动手前就要知道。**

拆解写完，`publish.py` 会把 `拆解.md` + 证据图写进 `assisthub` 仓库的 `docs/teardowns/<主题>/`，
更新归档清单，然后 `git commit + git push`。前置条件只有两条：

1. 仓库已 clone 在本地（默认 `~/Documents/Codex/assisthub`，可用 `$TEARDOWN_REPO` 或 `--repo` 改）；
2. `git push` 有权限（`gh auth status` 能看到 `repo` scope 即可）。

不想推的时候：`--no-push` 只本地提交、`--dry-run` 只打印不落盘。
**原片 `video.mp4`、`frames/`、`sheets/` 一律不入库**，只归档分析与证据图。
用户明确说"不要上传"时，必须带 `--no-push`，并在交付时说明"已归档到本地仓库，未推送"。

## 0. 环境（只做一次）

```bash
bash scripts/setup.sh            # 建 .venv（只要 imageio-ffmpeg）+ 体检 API 连通性
bash scripts/setup.sh --check    # 只体检
```

只要两样：`ffmpeg`（没有就用 `imageio-ffmpeg` 的静态版，`ffbin.py` 自动找）和能通 `api.bilibili.com` 的网络。
**不需要 Chrome、不需要 playwright**（那是抖音那条线的包袱）。

想要 1080P 和 CC 字幕，再上登录态（三选一，优先级从高到低）：

```bash
fetch.py ... --cookie "SESSDATA=xxxx; bili_jct=xxxx"      # 临时用
fetch.py ... --cookie-file ~/my-cookie.txt                 # 指定文件
export BILI_COOKIE="SESSDATA=xxxx"                         # 环境变量
```

或者放一份到默认位置，之后所有调用自动认（推荐）：

```bash
mkdir -p ~/.config/bili-video-teardown
printf 'SESSDATA=xxxx; bili_jct=xxxx\n' > ~/.config/bili-video-teardown/cookie
chmod 600 ~/.config/bili-video-teardown/cookie
```

不设也能跑：清晰度封顶 480P（实测 852×480）、没有 CC 字幕。**但烧进画面的字幕还在**，拆解不受影响。

> **cookie 的真正价值不是分辨率，是字幕轨**：有字幕轨就能精确到 0.1 秒检索全片原话；
> 没有就只能靠 `subband.sh` 逐秒裁字幕条去抄。长视频（>10 分钟）的差别是数量级的。
> 4K/HDR/1080P+ 高码率还要大会员，普通 cookie 只到 1080P。

## 1. 抓片

```bash
.venv/bin/python scripts/fetch.py "<链接>" --out ./<项目名> [--comments 20] [--p 2] [--no-danmaku]
```

| 文件 | 内容 |
|---|---|
| `video.mp4` | 原片（DASH 视频轨+音频轨已 ffmpeg 合并；拿不到 DASH 时退到 durl 单文件） |
| `meta.json` | 扁平元数据：标题/UP/发布/时长/播放/赞/币/藏/评/弹幕/清晰度 |
| `detail.json` | view 接口原文（要查更多字段来这里） |
| `danmaku.txt` | 弹幕 `<秒>\t<内容>`，按时间排序，**B 站独有的第二层证据** |
| `comments.txt` | 热门评论 + 楼中楼（`--comments N` 才有） |
| `subtitle.txt` | CC 字幕纯文本（有登录才有） |
| `page.jpg` | 封面，用来确认没抓错片子 |

耗时：17 分钟的片子约 40 秒（52MB+12MB 两条轨并发下载后本地合并）。
多P 视频默认抓链接里的 `?p=`，否则 P1；`--p N` 可指定。

## 2. 抽帧 + 分镜

```bash
bash scripts/frames.sh ./<项目名>/video.mp4 ./<项目名> [间隔秒|auto]
```

`auto`（默认）按总时长反推间隔，让全片落在 ~60 帧：17 分钟 → 每 17s 一帧。
短片（<3 分钟）会自动压到 3s 一帧，别手动填 5 去抽一条 30 秒的片子。

产出 `frames/`（单帧，时间码已烧进画面）、`sheets/`（6 帧一张 3×2）、`storyboard.jpg`（全片一屏，5 列）。

**看图的正确顺序**（省 token，也是这个 skill 的关键）：

1. 先读 `storyboard.jpg` —— 建立章节结构，顺便看有没有官方章节卡；
2. 再读 2–3 张 `sheets/*.jpg` —— 挑信息密度高的段落（图表、架构图、案例）；
3. 最后只对"要读字的地方"裁剪放大：

```bash
bash scripts/crop.sh ./<项目名>/video.mp4 340 0 0 852 480 ./<项目名>/c340.jpg 2
#                            时间秒      x y  w   h   输出              放大倍数
```

480P 原片要读小字就裁 2–3 倍；架构图/表格类镜头建议整帧 2 倍，别只裁一小块。

**要抄原话时，先看有没有 `subtitle.txt`**：

```bash
grep -nE "一半|2%|5%" ./<项目名>/subtitle.txt      # 定位到秒，一次搜全片
```

有字幕轨就用它，别抽帧硬读。没有字幕（未登录）才退到字幕带：

```bash
bash scripts/subband.sh ./<项目名>/video.mp4 325 36 /tmp/sub.jpg 110 3
#                                 起始秒 时长秒  输出      条高 列数
```

它把每 1 秒的"字幕条"裁下来拼成一张大图，一次读 30–40 秒的台词，比逐帧看图省 10 倍 token。

> **两个必须记住的坑**：① AI 字幕会把数字听错（实测 `2%` 被听成 `20%`），凡涉及数字的判断必须回画面裁帧确认；
> ② 字幕接口会返回**别的视频**的字幕，`fetch.py` 有三道校验（URL 含 aid+cid、条数、末条时间 vs 片长），
> 不要绕过它们。

## 3. 拆解

```bash
.venv/bin/python scripts/report.py ./<项目名> [--step 30]
```

生成 `拆解.md` 骨架：元数据表 + **弹幕最密的十段** + 时间轴（带该窗口最高频弹幕）+ 已嵌入分镜 + 待填的八问。
然后按 `references/analysis-rubric.md` 填。B 站知识区/财经区的片子，八问要这样落地：

1. **它声称什么**——抄烧在画面上的字幕原话，标时间码；不要转述。
2. **画面是什么做的**——真人出镜 / 自制动画 / 影视素材 / 新闻截图 / 数据截图，各占多少（抽样 61 帧估比例）。
3. **数字从哪来**——每个数字问分母、年份、统计者；对不上就标"叙事"。
4. **论证链条完整吗**——前提 → 机制 → 结论，指出跳步的那一环（这是知识区最常见的失分点）。
5. **约束与合规**——事实性风险、涉税/涉法表述、影视素材授权、引用是否标注。
6. **观众自己怎么说**——弹幕密度峰落在哪、纠错弹幕说了什么、高赞评论的质疑（往往比片子准）。
7. **它缺什么 / 我补得上什么**。
8. **可复用的方法论**——选题切口、结构、可视化手法、节奏，不是内容本身。

## 4. 归档到 GitHub（默认执行）

```bash
.venv/bin/python scripts/publish.py ./<项目名> --slug <主题名> [--summary "一句话结论"]
```

| 动作 | 说明 |
|---|---|
| 落盘 | `docs/teardowns/<主题名>/拆解.md` + `img/`（只拷拆解里**引用到**的图，不放抽帧全集） |
| 补头 | 自动补四行状态：状态 / 日期 / 证据基线 / 取代关系（已有则不动） |
| 压图 | 单张 >500 KB 自动压到 1600 宽、q=5~16，压到 500 KB 以内 |
| 改链 | `c845.jpg` → `img/c845.jpg`；`sheets/` 的嵌入行直接删掉 |
| 清单 | 在 `docs/teardowns/README.md` 的「当前清单」表末尾追加一行 |
| 提交 | `docs(teardowns): 归档 <标题>（B 站 <BV号>）` |
| 推送 | `git push origin HEAD`；远端有新提交时自动 fetch + rebase 重试一次，冲突则回退并保留本地提交 |

`--summary` 不填就从「## 五、结论」里取第一句当清单摘要。
退出码：`0` 成功（含"无变更"）｜`2` 已提交但推送失败（**不阻塞交付**，告诉用户手动 push）｜`3` 前置条件不满足。
`--no-push` 只提交、`--dry-run` 只打印、`--repo` 换仓库、`--slug` 换目录名。

> `publish.py` 与 `douyin-video-teardown/scripts/publish.py` **同源同一份**：它读 `meta.json` 自动识别平台
> （`bvid` → B 站，`aweme_id` → 抖音），再决定证据基线与 commit message。改一处要同步另一处。

> 归档完成后，交付话术里要给出 commit 号或 `docs/teardowns/README.md` 的路径，
> 让用户能一眼看到"这条片子进库了没有"。

## 5. 交付

- 正文放 2–4 张图：`storyboard.jpg` + 1 张关键帧 + 1 张放大裁剪；
- `present` 两个文件：`拆解.md` 和 `storyboard.jpg`；
- 结论先给判断（可信/半可信/纯叙事），再给证据；每个判断挂时间码，别按剧情顺序复述。

## 6. 验收（跑完自查）

```bash
head -c 12 ./<项目名>/video.mp4 | xxd | head -1   # 应含 ftyp
ls ./<项目名>/frames | wc -l                      # ≈ 时长/间隔
wc -l ./<项目名>/danmaku.txt                      # 弹幕条数，几千条属正常
git -C ~/Documents/Codex/assisthub log -1 --stat  # 归档提交里有拆解.md + img/
```

四条齐了才算跑完：`frames` 数量对、`storyboard.jpg` 每格有时间码、`meta.json` 有 owner 和 duration_s、
**归档提交已推送**（或明确告知用户未推送）。

## 常见坑

`references/bilibili-quirks.md` 记了实测踩过的几条（480P 天花板、qn 与实际码流不一致、durl 与 DASH 的区别、
弹幕是 deflate 压缩、CC 字幕要登录、章节接口常常是空的、B 站接口不吃代理）。动手前扫一眼。

归档这一步另外五个：

- **push 被拒（`rejected / fetch first`）**：仓库是多人共用的，别人先推过。`publish.py` 会自动
  `fetch + rebase --autostash` 再推一次；冲突时它会 `rebase --abort` 保留本地提交并返回 2，别硬来。
- **图片超 500 KB**：`docs/teardowns/README.md` 的规矩。脚本会压到 1600 宽、q=5~16；
  压完还超就打印警告——这时应该换一张更小的裁剪图，而不是放宽上限。
- **沙箱里 `mkdir(exist_ok=True)` 可能抛 EEXIST**：脚本已用 `if not exists` 兜住。
  自己写脚本时注意，别把"目录已存在"当成失败。
- **`git reset --hard` 会连脚本改动一起吞掉**——`publish.py` 本身在仓库里，调试时先 commit 或 stash 再回退。
- **图片引用正则要保留 alt 文本**：替换目标是 `![alt](path)` 整段，只替换 `](path)` 会吃掉 alt，
  `img/` 前缀要排在外层分组之后。

## 边界

只分析已公开发布的视频；不碰付费/私密内容、不绕登录墙（cookie 由使用者自己提供）、不把原片搬去二次发布。
抽帧与弹幕产物留在本地工作目录；**进 GitHub 的只有 `拆解.md` 和报告里引用到的证据图**。

> `.venv/`（约 47 MB，只有 imageio-ffmpeg）是本地缓存，跟着项目复制时删掉，第一次用跑一次 `setup.sh` 重建。
