#!/usr/bin/env python3
"""生成 拆解.md 骨架：元数据 + 弹幕密度曲线 + 时间轴 + 嵌入分镜 + 八问清单。

用法: python report.py <项目目录> [--step 30]
"""
from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from datetime import datetime, timezone, timedelta


def load_meta(d: str) -> dict:
    p = os.path.join(d, "meta.json")
    if os.path.exists(p):
        try:
            return json.load(open(p, encoding="utf-8"))
        except Exception:
            pass
    return {}


def fmt_dur(s) -> str:
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


def fmt_time(ts) -> str:
    if not ts:
        return "?"
    return datetime.fromtimestamp(int(ts), timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M")


def fmt_num(n) -> str:
    if n is None:
        return "?"
    n = int(n)
    if n >= 10000:
        return f"{n/10000:.1f}万"
    return str(n)


def load_danmaku(d: str) -> list[tuple[float, str]]:
    p = os.path.join(d, "danmaku.txt")
    out = []
    if not os.path.exists(p):
        return out
    with open(p, encoding="utf-8", errors="replace") as f:
        for line in f:
            t, _, txt = line.partition("\t")
            try:
                out.append((float(t), txt.strip()))
            except ValueError:
                continue
    return out


def danmaku_buckets(dm: list[tuple[float, str]], win: int, top: int = 10):
    if not dm:
        return [], 0
    buckets: dict[int, list[str]] = {}
    for t, s in dm:
        buckets.setdefault(int(t) // win, []).append(s)
    rows = []
    for b, items in buckets.items():
        # 挑有信息量的：去重、去掉纯符号/纯情绪重复
        uniq = []
        for s in items:
            if s not in uniq and len(s) >= 2:
                uniq.append(s)
        rows.append((b, len(items), uniq[:3]))
    rows.sort(key=lambda x: x[1], reverse=True)
    return rows[:top], len(dm)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("dir")
    ap.add_argument("--step", type=int, default=30, help="时间轴/弹幕统计粒度（秒）")
    a = ap.parse_args()
    d = a.dir
    m = load_meta(d)
    frames_dir = os.path.join(d, "frames")
    frames = sorted(os.listdir(frames_dir)) if os.path.isdir(frames_dir) else []
    dur_s = int(m.get("duration_s") or 0)

    dm = load_danmaku(d)
    hot, dm_total = danmaku_buckets(dm, a.step, top=10)
    dm_rate = f"{dm_total / (dur_s / 60):.1f} 条/分钟" if dur_s and dm_total else "-"

    # 时间轴：有弹幕就在"观众反应"列给出该窗口最热的一句
    win_text: dict[int, str] = {}
    if dm:
        grouped: dict[int, list[str]] = {}
        for t, s in dm:
            grouped.setdefault(int(t) // a.step, []).append(s)
        for b, items in grouped.items():
            c = Counter(items).most_common(1)
            if c:
                win_text[b] = c[0][0]

    rows = []
    for t in range(0, max(dur_s, a.step), a.step):
        b = t // a.step
        n = sum(1 for x, _ in dm if b * a.step <= x < (b + 1) * a.step)
        rows.append(f"| {t//60:02d}:{t%60:02d} |  |  | {n or ''} | {win_text.get(b, '')} |")

    hot_md = "\n".join(
        f"| {b*a.step//60:02d}:{b*a.step%60:02d}–{(b+1)*a.step//60:02d}:{(b+1)*a.step%60:02d} | {n} | "
        f"{' ／ '.join(x.replace('|', '/') for x in samples)} |"
        for b, n, samples in hot
    ) or "| - | - | 没抓到弹幕 |"

    shots = []
    if os.path.exists(os.path.join(d, "storyboard.jpg")):
        shots.append("![全片分镜](storyboard.jpg)")
    sd = os.path.join(d, "sheets")
    for s in (sorted(os.listdir(sd)) if os.path.isdir(sd) else []):
        shots.append(f"![{s}](sheets/{s})")

    subs = os.path.exists(os.path.join(d, "subtitle.txt"))
    cmts = os.path.exists(os.path.join(d, "comments.txt"))
    title = (m.get("title") or "").splitlines()
    title = (title[0] if title else "").strip()[:120] or "（未取到标题，看 meta.json）"

    md = f"""# 拆解 · {m.get('owner') or '未知 UP'}

| 项 | 值 |
|---|---|
| 标题 | {title} |
| UP 主 | {m.get('owner') or '?'}（mid {m.get('owner_mid') or '-'}） |
| 发布 | {fmt_time(m.get('pubdate'))} |
| 时长 | {fmt_dur(dur_s)}（{dur_s}s）· 分P {m.get('p') or 1} |
| 分区 | {m.get('tname') or '-'} |
| 数据 | 播放 {fmt_num(m.get('view'))} / 赞 {fmt_num(m.get('like'))} / 币 {fmt_num(m.get('coin'))} / 藏 {fmt_num(m.get('favorite'))} / 评 {fmt_num(m.get('reply'))} / 弹幕 {fmt_num(m.get('danmaku'))} |
| 抓取 | {m.get('resolution') or m.get('quality_name') or m.get('quality')} 原片 · {len(frames)} 帧 · 弹幕 {dm_total} 条（{dm_rate}） |
| 字幕 | {'有 subtitle.txt' if subs else '无（B 站 CC 基本要登录）'} · 评论 {'有' if cmts else '无'} |
| 原链接 | {m.get('url') or '-'} |

## 一、弹幕最密的十段（观众在哪炸了）

| 区间 | 条数 | 代表弹幕 |
|---|---|---|
{hot_md}

## 二、时间轴

| 时间 | 画面 | 它声称什么 | 弹幕 | 该窗口最高频 |
|---|---|---|---|---|
{chr(10).join(rows)}

## 三、分镜

{chr(10).join(shots)}

## 四、八问

1. **它声称什么**（抄原话，别转述）
   -
2. **画面证明了什么**（实拍/自制动画/素材图/数据截图，各占多少）
   -
3. **数字从哪来**（有源的标源，没源的标"叙事"）
   -
4. **论证链条完整吗**（前提→机制→结论，哪一环跳了）
   -
5. **约束与合规**（事实性风险、涉税/涉法表述、引用授权）
   -
6. **观众自己怎么说**（弹幕密度峰 + 高赞评论里的质疑）
   -
7. **它缺什么 / 我补得上什么**
   -
8. **可复用的方法论**（选题→结构→可视化→节奏）
   -

## 五、结论

（先给判断：可信/半可信/纯叙事，再给证据链；每个判断挂时间码。）
"""
    out = os.path.join(d, "拆解.md")
    with open(out, "w", encoding="utf-8") as f:
        f.write(md)
    print(f"[✓] {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
