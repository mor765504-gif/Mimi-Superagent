"""Tiny local state for alerting when the database itself is unreachable."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Optional

DB_FAILURES_BEFORE_ALERT = 3


class LocalState:
    def __init__(self, path):
        self.path = Path(path)
        try:
            self.data = json.loads(self.path.read_text())
            if not isinstance(self.data, dict):
                raise ValueError
        except (OSError, ValueError):
            self.data = {}

    def _save(self):
        tmp = self.path.with_suffix('.tmp')
        tmp.write_text(json.dumps(self.data))
        os.replace(tmp, self.path)

    def record_db_failure(self) -> Optional[str]:
        self.data['db_failures'] = int(self.data.get('db_failures', 0)) + 1
        action = None
        if self.data['db_failures'] >= DB_FAILURES_BEFORE_ALERT and not self.data.get('db_alerted'):
            self.data['db_alerted'] = True
            action = 'alert'
        self._save()
        return action

    def record_db_success(self) -> Optional[str]:
        action = 'recovered' if self.data.get('db_alerted') else None
        if self.data.get('db_failures') or self.data.get('db_alerted') or not self.path.exists():
            self.data = {'db_failures': 0, 'db_alerted': False}
            self._save()
        return action

    def undo_alert_flag(self):
        """Alert could not be delivered: try again next run."""
        self.data['db_alerted'] = False
        self._save()
