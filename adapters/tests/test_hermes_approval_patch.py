"""Approval localization preserves the upstream MCP read-only fix."""
import ast
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, Optional

from deploy.hermes import patch_hermes_approval as patch


# Reader shipped in Hermes merge 4b6884a (PR #133532). It has no AssistHub marker.
UPSTREAM_READER = '''def _annotation_read_only_hint(mcp_tool):
    annotations = getattr(mcp_tool, "annotations", None)
    if isinstance(annotations, dict):
        hint = annotations.get("readOnlyHint", annotations.get("read_only_hint"))
    else:
        hint = mcp_field(annotations, "read_only_hint", "readOnlyHint")
    return hint is True
'''


class ApprovalPatchTest(unittest.TestCase):
    def make_tree(self, root):
        for rel, edits in patch.EDITS.items():
            if rel == "tools/mcp_tool_registration.py":
                continue
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("\n".join(old for old, _ in edits))
        registration = root / "tools/mcp_tool_registration.py"
        registration.write_text(UPSTREAM_READER)
        return registration

    def test_upstream_reader_is_preserved_and_localization_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(tmp)
            registration = self.make_tree(root)
            patch.main(root)
            self.assertEqual(registration.read_text(), UPSTREAM_READER)
            namespace = {"json": json, "Optional": Optional}
            source = (root / "tools/mcp_tool_handlers.py").read_text()
            tree = ast.parse(source)
            nodes = [node for node in tree.body if isinstance(node, ast.Assign) or
                     (isinstance(node, ast.FunctionDef) and node.name == "_describe_gated_call")]
            exec(compile(ast.Module(body=nodes, type_ignores=[]), "patched-handler", "exec"), namespace)
            description = namespace["_describe_gated_call"]("google-workspace", "gmail_send",
                                                           {"to": "a@example.com", "subject": "测试", "body": "正文"})
            self.assertIn("个人 Gmail", description)
            self.assertIn("收件人：a@example.com", description)
            self.assertIn("主题：测试", description)
            adapter = (root / "plugins/platforms/feishu/adapter.py").read_text()
            self.assertIn("✅ 同意这一次", adapter)
            self.assertIn("已同意（仅这一次）", adapter)
            once = {p: p.read_bytes() for p in root.rglob("*.py")}
            patch.main(root)
            self.assertEqual({p: p.read_bytes() for p in once}, once)

    def test_missing_localization_anchor_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(tmp)
            self.make_tree(root)
            (root / "plugins/platforms/feishu/adapter.py").write_text("# changed upstream\n")
            before = {p: p.read_bytes() for p in root.rglob("*.py")}
            with self.assertRaisesRegex(SystemExit, "anchor not found once"):
                patch.main(root)
            self.assertEqual({p: p.read_bytes() for p in before}, before)

    def test_i18n_accessors_and_resolved_card_render_chinese(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()):
            root = Path(tmp)
            registration = self.make_tree(root)
            base = root / "gateway/platforms/base_exec_approval.py"
            base.write_text(patch.TEXT_OLD + '''
def ea_header_text():
    return t("gateway.exec_approval.header")
def ea_reason_label_text():
    return t("gateway.exec_approval.reason_label")
def format_approval_deadline_line(timeout_s):
    return t("gateway.exec_approval.deadline", window=format_approval_window(timeout_s))
def format_approval_timed_out_notice(timeout_s):
    return approval_timed_out_notice(format_approval_window(timeout_s))
''')
            adapter = root / "plugins/platforms/feishu/adapter.py"
            adapter.write_text(patch.I18N_LABELS_OLD + '''
class Approval:
    @property
    def _EA_REASON_LABEL(self):
        return f"**{t('gateway.exec_approval.reason_label')}:** "
    @property
    def _EA_SMART_DENY_LINE(self):
''' + patch.I18N_SMART_DENY_OLD + '''
    @property
    def _EA_ACTION_LABELS(self):
''' + patch.I18N_BUTTONS_OLD + '''
    @staticmethod
''' + patch.I18N_RESOLVED_OLD + '''
    async def send(self):
        if True:
''' + patch.SEND_OLD + '''
    def resolve(self):
''' + patch.RESOLVED_CALL_OLD)
            patch.main(root)
            self.assertEqual(registration.read_text(), UPSTREAM_READER)
            namespace = {"Any": Any, "Dict": Dict,
                         "_card": lambda title, color, body: (title, color, body)}
            exec(compile(base.read_text(), "patched-base", "exec"), namespace)
            exec(compile(adapter.read_text(), "patched-adapter", "exec"), namespace)
            self.assertEqual(namespace["ea_header_text"](), "秘秘要做的这件事需要你点头")
            self.assertEqual(namespace["ea_reason_label_text"](), "为什么问你")
            self.assertEqual(namespace["format_approval_deadline_line"](300), "5 分钟内不点就不执行。")
            self.assertEqual(namespace["format_approval_timed_out_notice"](300),
                             "⌛ 5 分钟没人点，所以没有执行。还要的话再跟我说一声。")
            approval = namespace["Approval"]()
            self.assertEqual(approval._EA_ACTION_LABELS["once"], "✅ 同意这一次")
            self.assertEqual(approval._EA_REASON_LABEL, "**为什么问你:** ")
            self.assertIn("自动审查判定为拒绝", approval._EA_SMART_DENY_LINE)
            title, color, body = approval._build_resolved_approval_card(
                choice="once", user_name="ou_private", summary="发邮件给 a@example.com")
            self.assertEqual((title, color), ("✅ 已同意（仅这一次）", "green"))
            self.assertIn("发邮件给 a@example.com", body)
            self.assertNotIn("ou_private", body)
            once = {p: p.read_bytes() for p in root.rglob("*.py")}
            patch.main(root)
            self.assertEqual({p: p.read_bytes() for p in once}, once)


if __name__ == "__main__":
    unittest.main()
