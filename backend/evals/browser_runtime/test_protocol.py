import unittest
from protocol import Case, FakeBrowser, run


class ProtocolTest(unittest.TestCase):
    def test_cases_and_reset(self):
        browser = FakeBrowser()
        self.assertEqual([r['status'] for r in run(browser)], ['PASS', 'PASS'])
        browser.open('interaction')
        self.assertEqual(browser.read('#result'), 'pending')

    def test_mismatch_and_unknown_fail(self):
        cases = (Case('mismatch', 'static', '#message', 'wrong'),
                 Case('unknown', 'https://example.invalid', '#message', 'x'))
        self.assertEqual([r['status'] for r in run(FakeBrowser(), cases)], ['FAIL', 'FAIL'])


if __name__ == '__main__':
    unittest.main()
