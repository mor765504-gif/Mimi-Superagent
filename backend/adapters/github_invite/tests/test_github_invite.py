"""Tests for github_invite adapter."""
import unittest
from unittest.mock import patch

from adapters.github_invite.contracts import (
    ORG_NAME,
    INVITATION_ACCEPT_URL,
    InvitationReceipt,
    extract_github_username,
)
from adapters.github_invite.inviter import invite_github_user


class TestGitHubInviteContracts(unittest.TestCase):
    def test_extract_username_various_formats(self):
        cases = [
            ("这是我的 github：https://github.com/yizhe 麻烦拉我", "yizhe"),
            ("github.com/red-partner", "red-partner"),
            ("https://github.com/alice123/", "alice123"),
            ("https://github.com/Bob-Developer/ 还有其他内容", "Bob-Developer"),
            ("没有链接的文本", None),
            ("https://github.com/pricing", None),  # reserved word
            ("https://github.com/join", None),  # reserved word
            ("https://github.com/settings", None),  # reserved word
        ]
        for text, expected in cases:
            with self.subTest(text=text):
                self.assertEqual(extract_github_username(text), expected)

    def test_receipt_formatting(self):
        r_success = InvitationReceipt(
            username="yizhe",
            org=ORG_NAME,
            status="INVITED",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp="2026-10-14T05:30:00Z"
        )
        md = r_success.to_lark_markdown()
        self.assertIn("@yizhe", md)
        self.assertIn("邀请已成功发出", md)
        self.assertIn(INVITATION_ACCEPT_URL, md)

        r_scope = InvitationReceipt(
            username="red",
            org=ORG_NAME,
            status="SCOPE_REQUIRED",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp="2026-10-14T05:30:00Z"
        )
        md_scope = r_scope.to_lark_markdown()
        self.assertIn("admin:org", md_scope)

        r_already = InvitationReceipt(
            username="bob",
            org=ORG_NAME,
            status="ALREADY_MEMBER",
            accept_url=INVITATION_ACCEPT_URL,
            timestamp="2026-10-14T05:30:00Z"
        )
        md_already = r_already.to_lark_markdown()
        self.assertIn("已在组织中", md_already)


class TestGitHubInviter(unittest.TestCase):
    @patch("adapters.github_invite.inviter._call_github_api")
    def test_invite_success(self, mock_api):
        # 1st call for user lookup, 2nd call for invitation
        mock_api.side_effect = [
            (200, {"id": 123456, "login": "yizhe"}),
            (201, {"id": 9999, "role": "direct_member"})
        ]
        receipt = invite_github_user("yizhe", token="fake-token")
        self.assertEqual(receipt.status, "INVITED")
        self.assertEqual(receipt.username, "yizhe")
        self.assertEqual(receipt.org, ORG_NAME)

    @patch("adapters.github_invite.inviter._call_github_api")
    def test_invite_user_not_found(self, mock_api):
        mock_api.return_value = (404, {"message": "Not Found"})
        receipt = invite_github_user("nonexistent_user", token="fake-token")
        self.assertEqual(receipt.status, "FAILED")
        self.assertIn("不存在", receipt.error_detail)

    @patch("adapters.github_invite.inviter._call_github_api")
    def test_invite_already_member(self, mock_api):
        mock_api.side_effect = [
            (200, {"id": 123456, "login": "yizhe"}),
            (422, {"message": "Validation Failed", "errors": [{"message": "Invitee is already a part of this organization."}]})
        ]
        receipt = invite_github_user("yizhe", token="fake-token")
        self.assertEqual(receipt.status, "ALREADY_MEMBER")

    @patch("adapters.github_invite.inviter._call_github_api")
    def test_invite_scope_required(self, mock_api):
        mock_api.side_effect = [
            (200, {"id": 123456, "login": "yizhe"}),
            (403, {"message": "You must be an admin to create an invitation to an organization."})
        ]
        receipt = invite_github_user("yizhe", token="fake-token")
        self.assertEqual(receipt.status, "SCOPE_REQUIRED")


if __name__ == "__main__":
    unittest.main()
