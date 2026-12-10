"""GitHub organization automated invitation contracts and parsing."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urlsplit

ORG_NAME = "Mimi-personal-agent"
INVITATION_ACCEPT_URL = f"https://github.com/orgs/{ORG_NAME}/invitation"

# Reserved paths that are NOT user profile names on GitHub
RESERVED_GITHUB_PATHS = {
    "about", "features", "pricing", "join", "security", "customer-stories",
    "enterprise", "team", "readme", "topics", "collections", "trending",
    "events", "explore", "settings", "orgs", "organizations", "login",
    "signup", "search", "pulls", "issues", "notifications", "marketplace",
    "codespaces", "sponsors", "contact", "site", "dashboard", "stars"
}

# Consume whole URL-like tokens so a nested or suffix hostname cannot match.
_GITHUB_PROFILE_RE = re.compile(
    r"(?:https?://|www\.|github\.com/)[^\s<>\"'，。！？（）【】]+",
    re.IGNORECASE,
)
_USERNAME_RE = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9]|-(?=[a-zA-Z0-9])){0,38}")


def extract_github_username(text: str) -> Optional[str]:
    """Extract a profile on github.com or www.github.com from message text."""
    if not isinstance(text, str) or not text:
        return None
    for match in _GITHUB_PROFILE_RE.finditer(text):
        # Plain links must start a token, including after Chinese punctuation.
        if match.start() and re.match(r"[\w/@?=&%.:+-]", text[match.start() - 1]):
            continue
        candidate = match.group().rstrip(".,!?;:)]}")
        if not candidate.lower().startswith(("http://", "https://")):
            candidate = "https://" + candidate
        try:
            url = urlsplit(candidate)
            valid_host = (
                url.hostname in {"github.com", "www.github.com"}
                and url.username is None
                and url.password is None
                and url.port in (None, 80, 443)
            )
        except ValueError:
            continue
        if not valid_host:
            continue
        username = url.path.removeprefix("/").removesuffix("/")
        if _USERNAME_RE.fullmatch(username) and username.lower() not in RESERVED_GITHUB_PATHS:
            return username
    return None


@dataclass(frozen=True)
class InvitationReceipt:
    username: str
    org: str
    status: str  # 'INVITED', 'ALREADY_MEMBER', 'FAILED', 'SCOPE_REQUIRED', 'UNKNOWN'
    accept_url: str
    timestamp: str
    error_detail: Optional[str] = None

    def to_lark_markdown(self) -> str:
        """Format the receipt for Lark group chat display."""
        time_str = self.timestamp.replace("T", " ")[:19]
        if self.status == "INVITED":
            return (
                f"📋 **【GitHub 组织邀请回执】**\n"
                f"• **受邀成员**：`@{self.username}`\n"
                f"• **目标组织**：`{self.org}`\n"
                f"• **当前状态**：✅ 邀请已成功发出\n"
                f"• **时间戳**：{time_str} UTC\n\n"
                f"👉 **点击下方链接一键接受并加入**：\n"
                f"<{self.accept_url}>"
            )
        elif self.status == "ALREADY_MEMBER":
            return (
                f"📋 **【GitHub 组织状态通知】**\n"
                f"• **成员**：`@{self.username}`\n"
                f"• **目标组织**：`{self.org}`\n"
                f"• **状态**：ℹ️ 该成员已在组织中或已有待接受的有效邀请。\n\n"
                f"👉 确认链接：<{self.accept_url}>"
            )
        elif self.status == "UNKNOWN":
            return (
                f"⚠️ **【GitHub 组织邀请结果待核实】**\n"
                f"• **受邀成员**：`@{self.username}`\n"
                f"• **目标组织**：`{self.org}`\n"
                f"• **状态**：发送结果未知，请先核实组织成员及待接受邀请，再决定后续操作。\n"
                f"• **详情**：{self.error_detail or '响应未确认'}"
            )
        elif self.status == "SCOPE_REQUIRED":
            return (
                f"⚠️ **【GitHub 组织邀请挂起】**\n"
                f"• **受邀成员**：`@{self.username}`\n"
                f"• **原因**：当前 GitHub 鉴权缺少 `admin:org` 权限，无法自动派发邀请。\n"
                f"• **处置指引**：请在管理员终端执行 `gh auth refresh -h github.com -s admin:org` 或配置 GITHUB_ORG_TOKEN。"
            )
        else:
            return (
                f"❌ **【GitHub 组织邀请失败】**\n"
                f"• **受邀成员**：`@{self.username}`\n"
                f"• **失败原因**：{self.error_detail or '未知错误'}"
            )
