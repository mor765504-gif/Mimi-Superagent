# B 站抓取实测坑（2026-10 验证）

## 0. 不需要浏览器，也不需要 yt-dlp

B 站的 `web-interface/view`、`player/playurl`、`x/v2/reply`、`comment.bilibili.com/<cid>.xml`
四个接口都是开放的，带一个普通 UA + `Referer: https://www.bilibili.com/` 就能用。
抖音那条线要驱动真 Chrome 是因为 Argus 签名拦直连，B 站没有这个问题——**照抄抖音的浏览器方案是纯浪费**。

## 1. 480P 是未登录的天花板

实测 `qn=116/112/80` 全部只返回 480P 码流：

```
qn=80 请求 → quality=64（接口说 720P）→ dash.video 里最大 id=32（852×480）
```

`quality` 字段是"本次请求想给到的档位"，**不代表 dash 里真有那条轨**。判断清晰度要看
`dash.video[].height` / `id`（16=360P, 32=480P, 64=720P, 80=1080P），别信 `quality`。
想上 1080P 只能给 `SESSDATA`；4K/HDR 还要大会员。

## 2. DASH 与 durl 是两套东西

- `fnval=4048` → `dash`：视频、音频分开（`.m4s`），需要 ffmpeg `-c copy` 合并。
  这是唯一能挑清晰度、挑编码的路径。视频优先选 `avc1`（兼容性最好，HEVC/AV1 有些工具解不了）。
- `fnval=1&platform=html5` → `durl`：单个 `.mp4`，音视频已封装，无需合并。
  未登录时这条能拿到 720P 封装（`format: mp4720`，文件名 `-1-192.mp4`），但 `durl` 可能分多段（`size` 大于阈值时切段），
  段间要用 concat 拼。

`fetch.py` 的策略：先试 DASH，失败再退 durl（两个 platform 各试一次）。合并失败时把视频轨单独留成
`video_noaudio.mp4`——**抽帧不需要声音**，别因为合并失败就整单重跑。

## 3. m4s 的坑

B 站的 `.m4s` 是 fMP4，头里有 `ftyp`+`moov`，`ffmpeg -i` 能直接读；但**不是**标准 MP4 容器，
所以 `is_mp4()` 那种只看 `ftyp` 的判断会误判成"没问题"。真正的验收是合并后的 `video.mp4` 能读出 Duration。

## 4. 弹幕是 deflate 压缩的

`https://comment.bilibili.com/<cid>.xml` 返回的 body **不是**明文 XML，`file` 会认成 `data`。
要 `zlib.decompress()`；有的节点返回 raw deflate，需要 `wbits=-15` 再试一次。
`curl --compressed` 也救不了（服务端没按 gzip 协商，直接吐 deflate 流）。

单条上限约 3000–6000 条（接口有 `maxlimit`），历史弹幕拿不全，但足够做"哪一段炸了"的统计。

## 5. CC 字幕：必须 wbi 签名，而且会给你错的文件

未登录时 `subtitle.subtitles == []`、`allow_submit=false`，这是正常的（要 SESSDATA）。

**坑一：`/x/player/v2`（不签名）会返回字幕条目，但 `subtitle_url` 是空串。**
必须走 `/x/player/wbi/v2`，带 `wts` + `w_rid`（mixin key 由 `nav` 接口的 `wbi_img.img_url` / `sub_url`
文件名拼出来，按固定置换表取前 32 位，再 md5）。`fetch.py` 里的 `wbi_query()` 就是这段。

**坑二：不加校验会拿到"别的视频"的字幕。** 实测一次拿到的是某条贵阳美食视频的 AI 字幕
（365 条、12 分 35 秒），时间轴和片长完全对不上。三道关必须都过：

1. URL 里必须含 `{aid}{cid}`（CDN 路径是 `prod/{aid}{cid}...`）；
2. `body` 条数非零；
3. 末条时间码 ≤ 片长 + 15s（或至少覆盖过半）。

三条任一不过就**不要落盘**——错字幕比没字幕危险得多，它会让整篇分析建立在不存在的原话上。

**坑三：AI 字幕（`lan=ai-zh`）会把数字听错。** 实测同一句，画面卡片写 `2%`，AI 字幕写成 `20%`。
**凡是涉及数字的判断，必须回画面裁一帧确认**，字幕只用来定位和抄长句。

## 5.1 有字幕之后，"抄原话"这件事的成本结构变了

17 分钟的片子 586 条字幕，一次 grep 就能把"一半/2%/5%"全部定位到秒。
`subband.sh` 那套逐秒裁字幕条的办法，只在**没有登录态**时才需要。
顺序应该是：先试字幕轨 → 没有才退到 subband → 再没有才逐帧看。

## 6. 官方章节（view_points）经常是空的

`player/v2` 里的 `view_points` 只有 UP 主手动标了章节才有。实测这条 17 分钟的片子返回 0 条。
章节结构要靠 `storyboard.jpg` 自己读：找章节卡（整屏大字）、找动画/素材切换的断点。

## 7. 接口不吃代理

本机 shell 默认带 `HTTP_PROXY=127.0.0.1:xxxx`，Python `urllib` 会照着走，然后 B 站直连反而被这个出口拦。
跑脚本时 `env -u HTTP_PROXY -u HTTPS_PROXY -u http_proxy -u https_proxy -u ALL_PROXY`，
或者 `curl --noproxy '*'`。诊断时先看 `setup.sh --check` 里那条 "B 站 API 可达"。

## 8. 短链 b23.tv 要跟一次 302

`b23.tv/xxxx` 是 302 到 `www.bilibili.com/video/BVxxx/?...`，`urllib` 跟随后正则抠 `BV[0-9A-Za-z]{10}` 即可。
分P 号只在 query 里（`?p=2`），别从 path 里找。

## 9. 评论接口没 wbi 也能用，但要限页

`x/v2/reply?type=1&oid=<aid>&sort=2&ps=20&pn=1` 直接可用（`sort=2` 按热度）。
`ps` 上限 20，翻页最多给 5 页就够——高赞评论在前两页，后面全是复读机。
楼中楼在 `replies[].replies[]` 里，UP 主的回复也在里面，值得抓三条。
