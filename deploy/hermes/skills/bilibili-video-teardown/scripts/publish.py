#!/usr/bin/env python3
"""把拆解产物归档进 assisthub 仓库的 docs/teardowns/，并推送到 GitHub。

用法:
  .venv/bin/python scripts/publish.py ./<项目名> [选项]

选项:
  --slug 主题名        目标目录名（默认从标题自动取）
  --summary "一句话"   写进 docs/teardowns/README.md 清单表的一句话结论
  --repo 路径          仓库根（默认 $TEARDOWN_REPO 或 ~/Documents/Codex/assisthub）
  --no-push            只本地提交，不推送
  --dry-run            只打印将要做什么，不落盘、不提交

归档规则（沿用 docs/teardowns/README.md 的约定）:
  - 只归档分析与证据图：拆解.md + img/（storyboard 与定向裁帧），单张压到 500 KB 以内
  - 原片 video.mp4、frames/、sheets/ 留在本地，不入库
  - 拆解.md 开头补齐四行状态：状态 / 日期 / 证据基线 / 取代关系
  - 同步更新 docs/teardowns/README.md 的「当前清单」表

退出码: 0 成功（含"无变更"）｜2 归档完成但推送失败｜3 前置条件不满足
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

MAX_IMG = 500 * 1024  # 单张图上限，README 里写死的规矩
HERE = Path(__file__).resolve().parent


def log(msg: str) -> None:
    print(msg, flush=True)


def run(cmd: list[str], cwd: Path | None = None) -> tuple[int, str]:
    p = subprocess.run(cmd, cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True)
    return p.returncode, (p.stdout + p.stderr).strip()


def ffmpeg() -> str | None:
    code, out = run([sys.executable, str(HERE / "ffbin.py")])
    return out.strip() if code == 0 and out.strip() else None


def slugify(title: str) -> str:
    """标题 → 目录名：去标点、截断，保留中文。"""
    s = re.sub(r"[《》【】「」（）()\[\]:：?!？!，,。.、/\\|*\"<>]", "", title)
    s = re.sub(r"\s+", "", s)
    return s[:24] or "untitled"


def shrink(img: Path) -> int:
    """超过 500 KB 就压：先缩到 1600 宽，再逐步降质量。返回最终字节数。"""
    if img.stat().st_size <= MAX_IMG:
        return img.stat().st_size
    exe = ffmpeg()
    if not exe:
        log(f"[!] {img.name} 超过 500KB 且没有 ffmpeg，原样入库（{img.stat().st_size // 1024}KB）")
        return img.stat().st_size
    tmp = img.with_suffix(".tmp.jpg")
    for q in (5, 8, 12, 16):
        code, _ = run([exe, "-hide_banner", "-loglevel", "error", "-y", "-i", str(img),
                       "-vf", "scale='min(1600,iw)':-2", "-q:v", str(q), str(tmp)])
        if code != 0 or not tmp.exists():
            break
        if tmp.stat().st_size <= MAX_IMG:
            shutil.move(tmp, img)
            return img.stat().st_size
    if tmp.exists():
        shutil.move(tmp, img)
        tmp.unlink(missing_ok=True)
    log(f"[!] {img.name} 压完仍 {img.stat().st_size // 1024}KB，超过 500KB 上限")
    return img.stat().st_size


def build_archive_md(src: Path, meta: dict, slug: str) -> str:
    """读本地 拆解.md，补状态头、改写图片路径、去掉 sheets 嵌入。"""
    text = src.read_text(encoding="utf-8")

    # 去掉 3×2 拼图（体积大且与 storyboard 重复）
    text = "\n".join(l for l in text.splitlines() if "sheets/" not in l)

    # 图片路径 → img/
    text = re.sub(r"\]\((?!img/|http)([^)/]+\.jpg)\)", r"](img/\1)", text)

    # 补四行状态头（已有就不动）
    if "**状态**" not in text.split("\n## ")[0]:
        title_line = next((l for l in text.splitlines() if l.startswith("# ")), f"# 拆解 · {slug}")
        n_sub = meta.get("subtitle_lines") or 0
        n_dm = meta.get("danmaku_lines") or 0
        n_frames = meta.get("frames") or 0
        base = (f"B 站 {meta.get('bvid', '?')} · {meta.get('quality_name', '?')} "
                f"（{meta.get('duration_s', 0) // 60}:{meta.get('duration_s', 0) % 60:02d}）"
                f" · CC 字幕 {n_sub} 条 + 弹幕 {n_dm} 条 + {n_frames} 帧分镜")
        head = (
            f"{title_line}\n\n"
            f"> **状态**：当前 ｜ **日期**：{date.today().isoformat()} ｜ "
            f"**证据基线**：{base} ｜ **取代关系**：无（首版）\n>\n"
            f"> 生成工具：[`bilibili-video-teardown`](../../../deploy/hermes/skills/"
            f"bilibili-video-teardown/SKILL.md)\n"
        )
        text = head + text[len(title_line):]
    return text


def update_index(repo: Path, slug: str, summary: str) -> bool:
    """在 docs/teardowns/README.md 的「当前清单」表末尾追加一行。"""
    idx = repo / "docs" / "teardowns" / "README.md"
    if not idx.exists():
        log("[!] 找不到 docs/teardowns/README.md，跳过清单更新")
        return False
    lines = idx.read_text(encoding="utf-8").splitlines()
    row = f"| [{slug}/拆解.md]({slug}/拆解.md) | {summary} | 当前 |"
    if any(f"({slug}/拆解.md)" in l for l in lines):
        log("[*] 清单里已有这个条目，跳过")
        return False
    try:
        start = next(i for i, l in enumerate(lines) if l.startswith("## 当前清单"))
    except StopIteration:
        log("[!] README 里没有「## 当前清单」小节，跳过")
        return False
    # 只在这一节的范围内找表格末行，别串到下一个 "## " 的表格里去
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    rows = [i for i in range(start, end) if lines[i].startswith("|")]
    if not rows:
        log("[!] 「当前清单」下面没有表格，跳过")
        return False
    lines.insert(rows[-1] + 1, row)
    idx.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return True


def first_sentence(text: str) -> str:
    """从「## 五、结论」里取第一句当清单摘要。"""
    m = re.search(r"##\s*五、结论[^\n]*\n+([^\n]+)", text)
    if not m:
        return "待补一句话结论"
    s = m.group(1).lstrip("> *")
    s = re.sub(r"\*\*", "", s).strip()
    parts = re.split(r"(?<=[。；])", s)
    return (parts[0] if parts else s)[:90]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--slug", default="")
    ap.add_argument("--summary", default="")
    ap.add_argument("--repo", default=os.environ.get("TEARDOWN_REPO",
                                                     "~/Documents/Codex/assisthub"))
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    proj = Path(a.project).expanduser().resolve()
    repo = Path(a.repo).expanduser().resolve()
    md = proj / "拆解.md"
    if not md.exists():
        log(f"[x] 没有 {md}，先跑 report.py 并填完八问")
        return 3
    if not (repo / ".git").exists():
        log(f"[x] {repo} 不是 git 仓库；用 --repo 指定，或先 clone")
        return 3
    code, remotes = run(["git", "remote", "-v"], cwd=repo)
    if "github.com" not in remotes:
        log(f"[x] {repo} 没有指向 github.com 的 remote")
        return 3

    meta: dict = {}
    mf = proj / "meta.json"
    if mf.exists():
        meta = json.loads(mf.read_text(encoding="utf-8"))
    for key, fname, pat in (("subtitle_lines", "subtitle.txt", None),
                            ("danmaku_lines", "danmaku.txt", None)):
        f = proj / fname
        meta[key] = len(f.read_text(encoding="utf-8").splitlines()) if f.exists() else 0
    frames = proj / "frames"
    meta["frames"] = len(list(frames.glob("*.jpg"))) if frames.is_dir() else 0

    title = meta.get("title") or md.stem
    slug = a.slug or slugify(title)
    dest = repo / "docs" / "teardowns" / slug
    # 只归档"拆解.md 里真正引用到"的图：报告里的证据图，不放抽帧全集
    refs = re.findall(r"!\[[^\]]*\]\((?!http)([^)]+\.jpg)\)", md.read_text(encoding="utf-8"))
    wanted = []
    for r in refs:
        name = Path(r).name
        if name not in wanted:
            wanted.append(name)
    imgs = [proj / n for n in wanted if (proj / n).exists()]
    if not imgs and (proj / "storyboard.jpg").exists():
        imgs = [proj / "storyboard.jpg"]

    log(f"[*] 归档：{title}")
    log(f"[*] 目标：docs/teardowns/{slug}/  （{len(imgs)} 张图）")
    if a.dry_run:
        log("[*] --dry-run：不落盘、不提交")
        return 0

    for d in (dest, dest / "img"):
        if not d.exists():
            try:
                d.mkdir(parents=True, exist_ok=True)
            except FileExistsError:  # 某些沙箱里 exist_ok 不生效
                pass

    text = build_archive_md(md, meta, slug)
    (dest / "拆解.md").write_text(text, encoding="utf-8")
    log("[✓] 拆解.md")

    for img in imgs:
        target = dest / "img" / img.name
        shutil.copy2(img, target)
        size = shrink(target)
        log(f"[✓] img/{img.name}  {size // 1024}KB")

    summary = a.summary or first_sentence(text)
    changed = update_index(repo, slug, summary)
    if changed:
        log("[✓] docs/teardowns/README.md 清单已更新")

    paths = [str(dest.relative_to(repo)), "docs/teardowns/README.md"]
    run(["git", "add", *paths], cwd=repo)
    code, _ = run(["git", "diff", "--cached", "--quiet"], cwd=repo)
    if code == 0:
        log("[*] 没有变更，无需提交")
        return 0

    msg = f"docs(teardowns): 归档 {title}（B 站 {meta.get('bvid', '?')}）"
    code, out = run(["git", "commit", "-m", msg], cwd=repo)
    if code != 0:
        log(f"[x] commit 失败：{out[:300]}")
        return 3
    log(f"[✓] commit  {msg}")

    if a.no_push:
        log("[*] --no-push：已提交，未推送")
        return 0

    code, out = run(["git", "push", "origin", "HEAD"], cwd=repo)
    if code != 0 and re.search(r"rejected|fetch first|non-fast-forward", out):
        # 远端被别人推过：拉一次、变基到 origin/<branch>，再推一次
        _, branch = run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo)
        log(f"[*] 远端有新提交，变基到 origin/{branch} 后重试…")
        run(["git", "fetch", "origin"], cwd=repo)
        rc, rb = run(["git", "rebase", "--autostash", f"origin/{branch}"], cwd=repo)
        if rc != 0:
            run(["git", "rebase", "--abort"], cwd=repo)
            log(f"[!] 变基冲突，已回退；本地提交保留，手动处理后 push：{rb[:200]}")
            return 2
        code, out = run(["git", "push", "origin", "HEAD"], cwd=repo)
    if code != 0:
        log(f"[!] 推送失败（本地已提交，可稍后手动 push）：{out[:300]}")
        return 2
    log(f"[✓] 已同步 GitHub：{out.splitlines()[-1] if out else 'ok'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
