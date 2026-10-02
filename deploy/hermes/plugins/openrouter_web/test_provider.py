"""Needs HERMES_SOURCE_ROOT (Hermes checkout providing plugins.web._common)."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.environ['HERMES_SOURCE_ROOT'])
spec = importlib.util.spec_from_file_location('openrouter_web_provider', Path(__file__).with_name('provider.py'))
provider = importlib.util.module_from_spec(spec)
spec.loader.exec_module(provider)


def hit(url, engine):
    return {'url': url, 'title': url, 'content': 'c', 'engine': engine}


class ProviderTests(unittest.TestCase):
    def test_engines_merge_in_order_and_dedupe(self):
        rows = {'exa': [hit('https://a/', 'exa'), hit('https://b', 'exa')],
                'perplexity': [hit('https://a', 'perplexity'), hit('https://c', 'perplexity')]}
        with mock.patch.object(provider, '_one_engine', side_effect=lambda e, q, n: rows[e]):
            result = provider.OpenRouterWebSearchProvider().search('q', 5)
        urls = [r['url'] for r in result['data']['web']]
        self.assertEqual(urls, ['https://a/', 'https://b', 'https://c'])

    def test_one_engine_failing_keeps_the_other(self):
        def one(engine, q, n):
            if engine == 'exa':
                raise OSError('500')
            return [hit('https://p', engine)]
        with mock.patch.object(provider, '_one_engine', side_effect=one):
            result = provider.OpenRouterWebSearchProvider().search('q', 5)
        self.assertEqual([r['url'] for r in result['data']['web']], ['https://p'])


if __name__ == '__main__':
    unittest.main()
