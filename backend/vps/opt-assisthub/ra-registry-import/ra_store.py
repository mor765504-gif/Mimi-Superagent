"""Owner-executed transactional RA baseline store. Never runs migration or fetches.

Requires migration 009. Runtime readers receive no write grants. All import
updates exclude personal state and source activation/HTTP columns. JSON fields
are archival import data; readers must use separate columns for current personal
and fetch state, rather than defaults embedded in normalized input.
"""
import argparse
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

from ra_import import digest


def validate(payload):
    if payload.get('schema_version') != 'assisthub-ra-normalized-v1':
        raise ValueError('unsupported_normalized_schema')
    for collection, identity in [('sources', 'source_seed_id'), ('opportunities', 'legacy_id')]:
        ids, legacy_ids = set(), set()
        for row in payload[collection]:
            UUID(row['id'])
            if row['id'] in ids or row[identity] in legacy_ids:
                raise ValueError('duplicate_import_identity')
            ids.add(row['id'])
            legacy_ids.add(row[identity])
            if not isinstance(row.get('raw'), dict):
                raise ValueError('missing_imported_raw')
    source_ids = {row['id'] for row in payload['sources']}
    if any(set(row.get('source_ids', [])) - source_ids for row in payload['opportunities']):
        raise ValueError('unresolved_source_reference')


def import_normalized(conn, payload):
    """Atomic insert/update/no-op accounting; caller supplies an owner connection.

    Uses the caller's transaction boundary as a savepoint when one is active.
    Does not commit an existing outer transaction. Concurrent imports serialize
    on an advisory transaction lock; personal updates never share imported SETs.
    """
    from psycopg.rows import tuple_row
    from psycopg.types.json import Jsonb
    validate(payload)
    batch_id = str(uuid4())
    counts = {kind: {'inserted': 0, 'updated': 0, 'unchanged': 0} for kind in ('sources', 'opportunities')}
    with conn.transaction():
        with conn.cursor(row_factory=tuple_row) as cur:
            cur.execute('SELECT pg_advisory_xact_lock(%s)', (71890345009,))
            cur.execute('INSERT INTO ra_import_batches(id,source_content_hash,baseline_as_of,comparison_as_of) VALUES(%s,%s,%s,%s)',
                        (batch_id, payload['source_content_hash'], payload['baseline_as_of'], payload['comparison_as_of']))
            for kind in ('sources', 'opportunities'):
                table = 'ra_' + kind  # fixed constants, never user SQL identifiers
                identity = 'source_seed_id' if kind == 'sources' else 'legacy_id'
                for row in payload[kind]:
                    content_hash = digest(row)
                    cur.execute(f'SELECT content_hash,{identity} FROM {table} WHERE id=%s FOR UPDATE', (row['id'],))
                    existing = cur.fetchone()
                    if existing and existing[1] != row[identity]:
                        raise ValueError('existing_identity_mismatch')
                    if existing and existing[0] == content_hash:
                        counts[kind]['unchanged'] += 1
                        continue
                    if existing:
                        # Deliberately excludes selected/contact state, source enabled,
                        # HTTP verification and all related personal timestamps.
                        cur.execute(f'UPDATE {table} SET normalized=%s,imported_raw=%s,content_hash=%s,import_batch_id=%s,updated_at=now() WHERE id=%s',
                                    (Jsonb(row), Jsonb(row['raw']), content_hash, batch_id, row['id']))
                        if kind == 'sources':
                            cur.execute('UPDATE ra_sources SET original_url=%s,canonical_url=%s WHERE id=%s',
                                        (row['original_url'], row['canonical_url'], row['id']))
                        counts[kind]['updated'] += 1
                    else:
                        columns = f'id,{identity},normalized,imported_raw,content_hash,import_batch_id'
                        values = [row['id'], row[identity], Jsonb(row), Jsonb(row['raw']), content_hash, batch_id]
                        if kind == 'sources':
                            columns += ',original_url,canonical_url'
                            values.extend([row['original_url'], row['canonical_url']])
                        cur.execute(f"INSERT INTO {table}({columns}) VALUES({','.join(['%s'] * len(values))})", values)
                        counts[kind]['inserted'] += 1
            cur.execute('UPDATE ra_import_batches SET statistics=%s WHERE id=%s', (Jsonb(counts), batch_id))
    return {'batch_id': batch_id, **counts}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('normalized_json')
    args = parser.parse_args()
    import psycopg
    # Credentials remain in the environment; never printed or saved in reports.
    with psycopg.connect(os.environ['DATABASE_URL']) as conn:
        result = import_normalized(conn, json.loads(Path(args.normalized_json).read_text()))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
