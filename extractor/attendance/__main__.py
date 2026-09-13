"""CLI: python -m attendance {migrate|run|query|map-docx}."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

MIGRATIONS = sorted((Path(__file__).resolve().parents[2] / 'migrations').glob('*.sql'))


def connect():
    import psycopg
    from psycopg.rows import dict_row
    url = os.environ.get('ATTENDANCE_DATABASE_URL') or os.environ['DATABASE_URL']
    return psycopg.connect(url, row_factory=dict_row, autocommit=True, connect_timeout=15)


def main(argv=None):
    parser = argparse.ArgumentParser(prog='attendance')
    parser.add_argument('--period', default=os.environ.get('ATTENDANCE_TEACHING_PERIOD', 'S2 2026'))
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('migrate')
    run = sub.add_parser('run')
    run.add_argument('--limit', type=int, default=int(os.environ.get('ATTENDANCE_MAX_ASSETS_PER_RUN', '25')))
    run.add_argument('--no-vision', action='store_true')
    query = sub.add_parser('query')
    query.add_argument('--week', type=int)
    query.add_argument('--json', action='store_true')
    mapper = sub.add_parser('map-docx')
    mapper.add_argument('path')
    args = parser.parse_args(argv)

    if args.command == 'map-docx':
        from .docx_map import map_docx
        mapped = map_docx(Path(args.path).read_bytes())
        for img in mapped.images:
            print(json.dumps({'week': img.week, 'heading': img.heading, 'position': img.position, 'media_path': img.media_path, 'bytes': len(img.bytes)}))
        return 0

    with connect() as conn:
        if args.command == 'migrate':
            with conn.transaction():  # all or nothing; SET LOCAL cannot leak through the pooler
                conn.execute('SET LOCAL search_path TO public')
                for migration in MIGRATIONS:  # every file is idempotent
                    conn.execute(migration.read_text())
                    print('migrated', migration.name)
        elif args.command == 'run':
            from .pipeline import run_once
            from .vision import make_vision_client
            vision = None if args.no_vision else make_vision_client()
            print(json.dumps(run_once(conn, vision, args.period, limit=args.limit), default=str))
        elif args.command == 'query':
            from .query import get_my_attendance_codes, render_table
            result = get_my_attendance_codes(conn, args.week, args.period)
            print(json.dumps(result, ensure_ascii=False, indent=1, default=str) if args.json else render_table(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
