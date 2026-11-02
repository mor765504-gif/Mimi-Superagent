import unittest

from assisthub_core.tools.feishu import is_allowed


class IsAllowedTest(unittest.TestCase):
    def test_deny_when_allowlist_env_empty(self):
        self.assertFalse(is_allowed("ou_alice", "", "p2p"))
        self.assertFalse(is_allowed("ou_alice", None, "p2p"))
        self.assertFalse(is_allowed("ou_alice", "   ", "p2p"))

    def test_allow_dm_when_open_id_listed(self):
        self.assertTrue(is_allowed("ou_alice", "ou_alice,ou_bob", "p2p"))

    def test_deny_dm_when_open_id_not_listed(self):
        self.assertFalse(is_allowed("ou_eve", "ou_alice,ou_bob", "p2p"))

    def test_deny_group_even_if_listed(self):
        self.assertFalse(is_allowed("ou_alice", "ou_alice", "group"))

    def test_allowlist_entries_are_trimmed(self):
        self.assertTrue(is_allowed("ou_alice", " ou_alice , ou_bob ", "p2p"))

    def test_unknown_chat_type_denied(self):
        self.assertFalse(is_allowed("ou_alice", "ou_alice", "p2m"))


if __name__ == "__main__":
    unittest.main()
