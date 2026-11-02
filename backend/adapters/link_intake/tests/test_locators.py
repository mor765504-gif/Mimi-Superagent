from datetime import datetime,timezone,timedelta
import unittest
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding,AuthorizationError
from adapters.link_intake.contracts import ContractError

class LocatorTests(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,10,7,tzinfo=timezone.utc)
        self.binding=HostBinding('host','task','current')
        self.locators=EphemeralLocators(self.binding,clock=lambda:self.now)
    def test_signed_url_only_opaque_token_leaves_host(self):
        url='https://example.org/media?token=synthetic-secret'
        token=self.locators.issue(url,(self.now+timedelta(minutes=60)).isoformat())
        self.assertTrue(token.startswith('locator:')); self.assertNotIn('secret',token)
        self.assertEqual(self.locators.resolve(token,binding=self.binding),url)
    def test_expired_host_mismatch_and_gc(self):
        token=self.locators.issue('https://example.org/a',(self.now+timedelta(minutes=60)).isoformat())
        with self.assertRaises(AuthorizationError):
            self.locators.resolve(token,binding=HostBinding('other','task','current'))
        self.now+=timedelta(minutes=60)
        with self.assertRaises(AuthorizationError): self.locators.resolve(token,binding=self.binding)
        self.assertEqual(self.locators.gc(),1)
    def test_bad_credential_url_and_expiry_rejected(self):
        for url,expiry in (('https://u:p@example.org/a',self.now+timedelta(minutes=1)),
                           ('file:///tmp/a',self.now+timedelta(minutes=1)),
                           ('https://example.org/a',self.now),
                           ('https://example.org/a',self.now+timedelta(minutes=61))):
            with self.subTest(url=url),self.assertRaises(ContractError): self.locators.issue(url,expiry.isoformat())
    def test_bound_capacity_no_durable_download_capabilities(self):
        locators=EphemeralLocators(self.binding,clock=lambda:self.now,max_entries=1)
        expiry=(self.now+timedelta(minutes=60)).isoformat()
        locators.issue('https://example.org/a',expiry)
        with self.assertRaises(ValueError): locators.issue('https://example.org/b',expiry)
        replacement=EphemeralLocators(self.binding,clock=lambda:self.now)
        with self.assertRaises(AuthorizationError): replacement.resolve('locator:missing',binding=self.binding)
