"""Pending SQLite repository. Transaction and connection belong to caller."""
import json


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


class ActionRepository:
    def __init__(self, conn):
        self.conn = conn

    def get(self, key):
        row = self.conn.execute('SELECT binding,state,task_id,receipt FROM meeting_action_intents WHERE request_key=?', (key,)).fetchone()
        if row is None:
            return None
        return {'binding': json.loads(row[0]), 'state': row[1], 'task_id': row[2],
                'receipt': json.loads(row[3]) if row[3] is not None else None}

    def claim(self, key, binding):
        self.conn.execute('INSERT INTO meeting_action_intents(request_key,binding,state) VALUES (?,?,?) ON CONFLICT(request_key) DO NOTHING', (key, encode(binding), 'pending'))
        row = self.get(key)
        if row['binding'] != binding:
            raise ValueError('intent conflict')
        return row

    def unknown(self, key):
        self.conn.execute("UPDATE meeting_action_intents SET state='unknown' WHERE request_key=? AND state='pending'", (key,))

    def complete(self, key, task_id, receipt):
        self.conn.execute("UPDATE meeting_action_intents SET state='complete', task_id=?, receipt=? WHERE request_key=? AND state IN ('pending','unknown')", (task_id, encode(receipt), key))
        return self.get(key)
