from datetime import datetime, timezone
import tempfile
import unittest

from adapters.link_intake.fetch import SecureFetcher, FetchError
from adapters.link_intake.locators import EphemeralLocators
from adapters.link_intake.retention import HostBinding
from adapters.link_intake.providers.generic_html import GenericHTMLProvider


class TunPolicyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def addresses(self, values, url='https://public.example/', configured='198.18.0.0/16'):
        f = SecureFetcher(self.tmp.name, resolver=lambda *_: values, fake_ip_range=configured)
        return f._addresses(url)

    def test_only_configured_dns_sentinel(self):
        self.assertEqual(self.addresses(['198.18.1.2']), ('198.18.1.2',))
        for address in ('127.0.0.1', '10.0.0.1', '169.254.169.254', '192.168.1.1', '198.19.1.1', '::1'):
            with self.subTest(address=address), self.assertRaises(FetchError):
                self.addresses([address])
        with self.assertRaises(FetchError):
            self.addresses(['198.18.1.2'], 'https://198.18.1.2/')
        with self.assertRaises(FetchError):
            self.addresses(['198.18.1.2'], configured=None)
        with self.assertRaises(ValueError):
            self.addresses(['10.0.0.1'], configured='10.0.0.0/8')
        with self.assertRaises(FetchError):
            self.addresses(['198.18.1.2','127.0.0.1'])

    def test_generic_resolution_requires_safe_url_and_binds_locator(self):
        now = datetime.now(timezone.utc)
        binding = HostBinding('owner','task','selector')
        vault = EphemeralLocators(binding, clock=lambda: now)
        provider = GenericHTMLProvider(vault, clock=lambda: now)
        result = provider.resolve('https://www.iana.org/domains/reserved', {})
        result.validate()
        self.assertEqual(vault.resolve(result.candidates[0].locator, binding=binding), result.canonical_url)
        self.assertFalse(provider.can_handle('http://user:password@example.com/'))

if __name__ == '__main__':
    unittest.main()

class MimiFactoryTests(unittest.TestCase):
    def test_preserves_existing_provider_order_and_explicit_tun(self):
        from deploy.mimi_cli.mimi_link_features import build_link_intake
        from adapters.link_intake.service import ProviderRegistry
        with tempfile.TemporaryDirectory() as root:
            binding = HostBinding('owner', 'task', 'selector')
            class Platform:
                def can_handle(self, url): return 'platform.example' in url
            platform = Platform()
            service = build_link_intake(stage_root=root, core=object(), retention=object(),
                binding=binding, provider_factory=lambda fetcher, vault: ProviderRegistry({'platform': platform}),
                fake_ip_range='198.18.0.0/16')
            self.assertEqual(list(service.providers.providers), ['platform', 'generic_html'])
            self.assertIs(service.providers.providers['platform'], platform)
            self.assertEqual(str(service.fetcher.fake_ip_range), '198.18.0.0/16')
            generic = service.providers.providers['generic_html']
            self.assertFalse(generic.can_handle('https://platform.example/item'))
            self.assertTrue(generic.can_handle('https://www.iana.org/'))
