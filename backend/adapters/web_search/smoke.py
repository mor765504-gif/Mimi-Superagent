"""Manual network check for the coordinator; never run by the test suite."""
import argparse
import asyncio
import json

from .transport import DuckDuckGoSearch


async def run(argv=None, *, search=None):
    parser = argparse.ArgumentParser(description='One direct DDG HTML search; use public non-sensitive text.')
    parser.add_argument('query')
    parser.add_argument('--domain', action='append', default=[])
    parser.add_argument('--max-results', type=int, default=3)
    parser.add_argument('--timeout', type=float, default=10)
    args = parser.parse_args(argv)
    transport = search if search is not None else DuckDuckGoSearch()
    result = await transport.search(args.query, allowed_domains=args.domain,
                                    max_results=args.max_results, timeout_s=args.timeout)
    # Default summary avoids persisting raw search pages, queries or snippets.
    print(json.dumps({'status': result['status'], 'result_count': len(result['results']),
                      'source_count': len(result['sources']), 'coverage_gaps': result['coverage_gaps'],
                      'verification_levels': sorted({s['verification_level'] for s in result['sources']})}))
    if result['status'] == 'rate_limited':
        return 3
    return 0 if result['status'] == 'ok' and result['results'] else 2


def main():
    return asyncio.run(run())


if __name__ == '__main__':
    raise SystemExit(main())
