"""Concrete source adapters and host consumer for UI26 routines.

Hermes uses its existing jobs endpoints. Systemd bindings are explicit trusted
unit names, never derived from a UI name or accepted from a browser request.
"""
import json
import re
import subprocess
from urllib.parse import quote
from assisthub_core.ui26_routines import RoutineError


class HermesJobs:
    def __init__(self, request, result_reader=None):
        # request(path, method='GET', body=None) is authenticated host transport.
        self.request, self.result_reader = request, result_reader

    def list(self):
        return self.request('/api/jobs?include_disabled=true')['jobs']

    @staticmethod
    def _is_not_found_error(exc):
        status = getattr(exc, 'status', None)
        code = getattr(exc, 'code', None)
        if status == 404 or code == 404:
            return True
        msg = str(exc).lower()
        return '404' in msg or 'not found' in msg

    def read(self, job_id):
        try:
            reply = self.request('/api/jobs/' + quote(job_id, safe=''))
        except RoutineError:
            raise
        except Exception as exc:
            if self._is_not_found_error(exc):
                raise RoutineError('JOB_DELETED', f'Hermes job not found: {job_id}', 404) from exc
            raise
        job = reply.get('job') if isinstance(reply, dict) else None
        if job is None:
            raise RoutineError('JOB_DELETED', f'Hermes job not found: {job_id}', 404)
        if not isinstance(job, dict) or type(job.get('enabled')) is not bool:
            raise RoutineError('INVALID_SOURCE', 'Hermes job omitted enabled', 502)
        enabled = job['enabled'] and not job.get('paused', False)
        # Runtime stats do not change configuration identity. Preserve native revision when supplied.
        config = {k: job[k] for k in ('id', 'name', 'schedule', 'prompt', 'deliver', 'skills', 'skill', 'repeat', 'updated_at', 'version') if k in job}
        config['enabled'] = enabled
        return {'enabled': enabled, 'configuration': config, 'schedule': job.get('schedule')}

    def configuration_after(self, before, enabled):
        return {**before, 'enabled': enabled}

    def set_enabled(self, job_id, enabled):
        try:
            return self.request('/api/jobs/' + quote(job_id, safe='') + ('/resume' if enabled else '/pause'), method='POST', body={})
        except RoutineError:
            raise
        except Exception as exc:
            if self._is_not_found_error(exc):
                raise RoutineError('JOB_DELETED', f'Hermes job not found: {job_id}', 404) from exc
            raise

    def read_result(self, job_id, result_ref):
        # Jobs API has no result-body endpoint. Use host's actual artifact/result reader.
        if self.result_reader is None:
            raise RoutineError('RESULT_UNAVAILABLE', 'Hermes result reader is not bound', 503)
        return self.result_reader(job_id, result_ref)


class SystemdTimers:
    def __init__(self, units, run=None, result_reader=None, user=False):
        self.units = dict(units)
        self.run = run or subprocess.run
        self.result_reader, self.user = result_reader, user
        for unit in self.units.values():
            if not re.fullmatch(r'[A-Za-z0-9_@.:-]+\.timer', unit):
                raise ValueError('Explicit timer unit required')

    def _exec(self, args):
        command = ['systemctl'] + (['--user'] if self.user else []) + args
        try:
            reply = self.run(command, check=True, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RoutineError('TIMER_UNAVAILABLE', 'systemctl operation failed', 503) from exc
        return reply.stdout

    def _unit(self, job_id):
        if job_id not in self.units:
            raise RoutineError('TIMER_FORBIDDEN', 'Timer has no trusted unit binding', 403)
        return self.units[job_id]

    def read(self, job_id):
        unit = self._unit(job_id)
        fields = dict(line.split('=', 1) for line in self._exec([
            'show', unit, '--property=Id,LoadState,ActiveState,UnitFileState,FragmentPath,TimersCalendar']).splitlines() if '=' in line)
        if fields.get('LoadState') != 'loaded' or fields.get('ActiveState') not in ('active', 'inactive'):
            raise RoutineError('TIMER_UNKNOWN', 'Timer is missing or in a transitional state', 503)
        if fields.get('UnitFileState') not in ('enabled', 'disabled') or (fields['ActiveState'] == 'active') != (fields['UnitFileState'] == 'enabled'):
            raise RoutineError('TIMER_UNKNOWN', 'Timer active/configured state is mixed or unsupported; inspect the actual unit', 503)
        enabled = fields['ActiveState'] == 'active'
        config = {'unit': fields.get('Id', unit), 'enabled': enabled,
                  'unit_file_state': fields.get('UnitFileState'), 'fragment': fields.get('FragmentPath'), 'schedule': fields.get('TimersCalendar')}
        return {'enabled': enabled, 'configuration': config, 'schedule': fields.get('TimersCalendar')}

    def configuration_after(self, before, enabled):
        return {**before, 'enabled': enabled, 'unit_file_state': 'enabled' if enabled else 'disabled'}

    def set_enabled(self, job_id, enabled):
        self._exec(['enable' if enabled else 'disable', '--now', self._unit(job_id)])

    def read_result(self, job_id, result_ref):
        self._unit(job_id)
        if self.result_reader is None:
            raise RoutineError('RESULT_UNAVAILABLE', 'Timer result reader is not bound', 503)
        return self.result_reader(job_id, result_ref)


class RoutineConsumer:
    """Wire to provider terminal callback and existing host periodic tick.

    Events use explicit provider/job_id/run_id/status/terminal_at/result_ref from
    the verified source. This is not the Hermes session Runs API.
    """
    def __init__(self, service, identities):
        self.service, self.identities = service, tuple(identities)

    def tick(self):
        return [self.service.poll(identity) for identity in self.identities]

    def terminal(self, event):
        inserted = self.service.record_terminal(**{k: event[k] for k in ('provider', 'job_id', 'run_id', 'status', 'terminal_at')}, result_ref=event.get('result_ref'))
        return {'inserted': inserted, 'projections': self.tick()}
