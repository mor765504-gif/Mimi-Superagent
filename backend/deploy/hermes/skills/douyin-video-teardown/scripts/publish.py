#!/usr/bin/env python3
"""把拆解产物归档进 assisthub 仓库的 docs/teardowns/，并推送到 GitHub。

平台自适应：读 meta.json 判断来源（有 bvid → B 站；有 aweme_id → 抖音），
据此生成「证据基线」与 commit message，因此 B 站版与抖音版共用同一份代码。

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
SKILL = HERE.parent.name          # bilibili-video-teardown / douyin-video-teardown

# 图片引用：排除外链、已归档路径、data URI。三段分组 = ![alt]( / 路径 / )
IMG_REF = re.compile(
    r"(!\[[^\]]*\]\()(?!https?:|data:|img/)([^)\s]+\.(?:jpg|jpeg|png))(\))", re.I)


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
    """标题 → 目录名：去掉话题标签、emoji、标点，保留中文。"""
    s = re.sub(r"#\S+", "", title)                              # 抖音的 #话题
    s = re.sub(r"[《》【】「」（）()\[\]:：?!？!，,。.、/\\|*\"'<>~`@$%^&+=]", "", s)
    s = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]", "", s)  # emoji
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


# ---------- 平台差异都收在这里 ----------

def platform_of(meta: dict) -> str:
    if meta.get("bvid"):
        return "bilibili"
    if meta.get("aweme_id"):
        return "douyin"
    return "unknown"


def count_lines(p: Path) -> int:
    return len(p.read_text(encoding="utf-8").splitlines()) if p.exists() else 0


def evidence_base(meta: dict, proj: Path, frames_n: int) -> str:
    """拼「证据基线」那一行：来源 + 时长 + 拿到了哪几层证据。"""
    plat = platform_of(meta)
    if plat == "bilibili":
        dur = int(meta.get("duration_s") or 0)
        head = [f"B 站 {meta['bvid']}"]
        if meta.get("quality_name"):
            head.append(str(meta["quality_name"]))
        if dur:
            head.append(f"{dur // 60}:{dur % 60:02d}")
        ev = []
        n_sub = count_lines(proj / "subtitle.txt")
        n_dm = count_lines(proj / "danmaku.txt")
        if n_sub:
            ev.append(f"CC 字幕 {n_sub} 条")
        if n_dm:
            ev.append(f"弹幕 {n_dm} 条")
        if frames_n:
            ev.append(f"{frames_n} 帧分镜")
        return " · ".join(head) + (" · " + " + ".join(ev) if ev else "")

    if plat == "douyin":
        dur = int((meta.get("duration_ms") or 0) / 1000)
        head = [f"抖音 {meta['aweme_id']}"]
        if meta.get("author"):
            head.append(f"@{meta['author']}")
        if dur:
            head.append(f"{dur // 60}:{dur % 60:02d}")
        ev = []
        n_cm = count_lines(proj / "comments.txt")
        if n_cm:
            ev.append(f"评论区 {n_cm} 条")
        if frames_n:
            ev.append(f"{frames_n} 帧分镜")
        return " · ".join(head) + (" · " + " + ".join(ev) if ev else "")

    return f"{meta.get('title') or '来源未知'} · {frames_n} 帧分镜"


def commit_subject(title: str, meta: dict) -> str:
    plat = platform_of(meta)
    if plat == "bilibili":
        return f"docs(teardowns): 归档 {title}（B 站 {meta.get('bvid')}）"
    if plat == "douyin":
        return f"docs(teardowns): 归档 {title}（抖音 {meta.get('aweme_id')}）"
    return f"docs(teardowns): 归档 {title}"


def build_archive_md(src: Path, meta: dict, slug: str, frames_n: int, proj: Path) -> str:
    """读本地 拆解.md，补状态头、改写图片路径、去掉 sheets 嵌入。"""
    text = src.read_text(encoding="utf-8")

    # 去掉 3×2 拼图（体积大且与 storyboard 重复）
    text = "\n".join(l for l in text.splitlines() if "sheets/" not in l)

    # 图片路径 → img/（统一扁平化，见 collect_images）
    text = IMG_REF.sub(
        lambda m: f"{m.group(1)}img/{Path(m.group(2)).name}{m.group(3)}", text)

    # 补四行状态头（已有就不动）
    if "**状态**" not in text.split("\n## ")[0]:
        title_line = next((l for l in text.splitlines() if l.startswith("# ")), f"# 拆解 · {slug}")
        head = (
            f"{title_line}\n\n"
            f"> **状态**：当前 ｜ **日期**：{date.today().isoformat()} ｜ "
            f"**证据基线**：{evidence_base(meta, proj, frames_n)} ｜ **取代关系**：无（首版）\n>\n"
            f"> 生成工具：[`{SKILL}`](../../../deploy/hermes/skills/{SKILL}/SKILL.md)\n"
        )
        text = head + text[len(title_line):]
    return text


def collect_images(md: Path, proj: Path) -> list[Path]:
    """只归档「拆解.md 里真正引用到」的图：报告里的证据图，不放抽帧全集。

    引用可能写成 c845.jpg、frames/0034.jpg 或 ../foo.jpg——统一按文件名找，
    归档后都扁平化到 img/ 下。sheets/ 那几行会在归档时删掉，不算引用。
    """
    body = "\n".join(l for l in md.read_text(encoding="utf-8").splitlines()
                     if "sheets/" not in l)
    seen: dict[str, Path] = {}
    for m in IMG_REF.finditer(body):
        ref = m.group(2)
        cand: Path | None = proj / ref
        if not cand.exists():
            hits = [p for p in proj.rglob(Path(ref).name) if p.is_file()]
            cand = hits[0] if hits else None
        if cand and cand.exists():
            seen.setdefault(cand.name, cand)
    return list(seen.values())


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
    """从结论小节取第一句当清单摘要（B 站是「五、结论」，抖音是「四、结论」）。"""
    m = re.search(r"##\s*[一二三四五六七八九十]+、结论[^\n]*\n+([^\n]+)", text)
    if not m:
        return "待补一句话结论"
    s = m.group(1).lstrip("> *")
    s = re.sub(r"\*\*", "", s).strip()
    parts = re.split(r"(?<=[。；])", s)
    return (parts[0] if parts else s).rstrip("；;，, ")[:90]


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
    frames = proj / "frames"
    frames_n = len(list(frames.glob("*.jpg"))) if frames.is_dir() else 0

    title = meta.get("title") or md.stem
    slug = a.slug or slugify(title)
    dest = repo / "docs" / "teardowns" / slug
    imgs = collect_images(md, proj)
    archived = bool(re.search(r"\]\(img/", md.read_text(encoding="utf-8")))
    if not imgs and not archived and (proj / "storyboard.jpg").exists():
        imgs = [proj / "storyboard.jpg"]   # 拆解里没嵌图，至少放一张全片分镜

    log(f"[*] 归档：{title}")
    log(f"[*] 来源：{platform_of(meta)} ｜ 证据基线：{evidence_base(meta, proj, frames_n)}")
    if not imgs and archived:
        log(f"[*] 目标：docs/teardowns/{slug}/  （沿用已归档的 img/，不重复拷贝）")
    else:
        log(f"[*] 目标：docs/teardowns/{slug}/  （{len(imgs)} 张图）")
    if a.dry_run:
        for i in imgs:
            log(f"    · {i.relative_to(proj)} → img/{i.name}")
        log("[*] --dry-run：不落盘、不提交")
        return 0

    for d in (dest, dest / "img"):
        if not d.exists():
            try:
                d.mkdir(parents=True, exist_ok=True)
            except FileExistsError:  # 某些沙箱里 exist_ok 不生效
                pass

    text = build_archive_md(md, meta, slug, frames_n, proj)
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

    msg = commit_subject(title, meta)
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
