"""VNext18 L01-L04 tests: BusinessClock, virtual-time endurance, fault stress matrix, and real soak."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[3]
for _p in (str(ROOT), str(ROOT / 'core')):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from assisthub_core.clock import BusinessClock, SystemClock, VirtualClock, coerce_business_clock  # noqa: E402
from deploy.mimi_cli.mimi_maintenance_daemon import (  # noqa: E402
    MaintenanceDaemon,
    MaintenanceSignal,
    run_mgrs_runtime_health_probe,
)
from engineering.parallel_control.endurance_harness import (  # noqa: E402
    HORIZON_SECONDS,
    run_real_soak,
    run_stress_matrix,
    run_virtual_endurance,
)


def test_l01_system_and_virtual_clock_contracts_and_dst():
    sys_clk = SystemClock('Asia/Shanghai')
    assert isinstance(sys_clk, BusinessClock)
    assert sys_clk.timezone_name() == 'Asia/Shanghai'
    assert sys_clk.now().tzinfo == timezone.utc
    assert sys_clk.local_now().utcoffset() == timedelta(hours=8)
    assert isinstance(sys_clk.timestamp(), float)
    assert sys_clk.monotonic() > 0.0
    assert isinstance(coerce_business_clock(None), SystemClock)

    # VirtualClock: spring-forward 2026-03-08 in America/New_York (06:59 UTC -> 01:59 EST; 07:00 UTC -> 03:00 EDT)
    vclk = VirtualClock(datetime(2026, 3, 8, 6, 30, 0, tzinfo=timezone.utc), tz_name='America/New_York')
    assert isinstance(vclk, BusinessClock)
    os_wall_before = time.time()
    mono_before = vclk.monotonic()

    assert vclk.local_now().utcoffset() == timedelta(hours=-5)
    assert vclk.local_now().hour == 1

    vclk.advance(3600)  # 07:30 UTC -> 03:30 EDT (-04:00)
    assert vclk.local_now().utcoffset() == timedelta(hours=-4)
    assert vclk.local_now().hour == 3

    # Fall-back 2026-11-01 in America/New_York (05:30 UTC -> 01:30 EDT; 06:30 UTC -> 01:30 EST)
    vclk.advance_to(datetime(2026, 11, 1, 5, 30, 0, tzinfo=timezone.utc))
    assert vclk.local_now().utcoffset() == timedelta(hours=-4)
    assert vclk.local_now().hour == 1
    vclk.advance(3600)
    assert vclk.local_now().utcoffset() == timedelta(hours=-5)
    assert vclk.local_now().hour == 1

    # Wall rollback and forward jump preserve real monotonic clock and never touch OS wall clock
    vclk.jump_wall(-7200)
    assert vclk.local_now().utcoffset() == timedelta(hours=-4)
    vclk.jump_wall(10800)
    assert len(vclk.wall_jumps()) == 2
    assert vclk.monotonic() >= mono_before
    assert abs(time.time() - os_wall_before) < 5.0

    # Timezone switching preserves UTC instant while shifting local_now()
    utc_before = vclk.now()
    vclk.set_timezone('Asia/Tokyo')
    assert vclk.timezone_name() == 'Asia/Tokyo'
    assert vclk.now() == utc_before
    assert vclk.local_now().utcoffset() == timedelta(hours=9)

    assertions = unittest.TestCase()
    with assertions.assertRaises(ValueError):
        vclk.advance(-10)
    with assertions.assertRaises(ValueError):
        vclk.advance_to(utc_before - timedelta(seconds=1))
    with assertions.assertRaises(ValueError):
        VirtualClock(datetime(2026, 1, 1, 0, 0, 0))  # naive rejected


class V18EnduranceTests(unittest.TestCase):
    def test_l01_maintenance_daemon_clock_injection(self):
        vclk = VirtualClock(datetime(2026, 5, 1, 0, 0, 0, tzinfo=timezone.utc))
        daemon = MaintenanceDaemon(clock=vclk)
        assert daemon.due_triggers() == ['health_probe', 'upstream_delta', 'regression_check']
        res = daemon.run_cycle([
            MaintenanceSignal(
                trigger_kind='health_probe',
                source_id='hp',
                component='gateway',
                ok=True,
                observed_at=vclk.timestamp(),
            ),
        ])
        assert res['status'] == 'IDLE'
        assert res['tokens_used'] == 0
        assert daemon.due_triggers() == ['upstream_delta', 'regression_check']
        vclk.advance(600)
        assert daemon.due_triggers() == ['health_probe', 'upstream_delta', 'regression_check']

        probe = run_mgrs_runtime_health_probe(clock=vclk)
        assert len(probe) == 1 and probe[0].ok is True
        assert probe[0].observed_at == vclk.timestamp()

    def test_l02_virtual_endurance_horizons_24h(self):
        self._check_l02_virtual_endurance_horizon('24h')

    def test_l02_virtual_endurance_horizons_72h(self):
        self._check_l02_virtual_endurance_horizon('72h')

    def test_l02_virtual_endurance_horizons_7d(self):
        self._check_l02_virtual_endurance_horizon('7d')

    def test_l02_virtual_endurance_horizons_30d(self):
        self._check_l02_virtual_endurance_horizon('30d')

    def _check_l02_virtual_endurance_horizon(self, horizon: str):
        start_at = datetime(2026, 1, 15, 0, 0, 0, tzinfo=timezone.utc) if horizon == '30d' else None
        report = run_virtual_endurance(horizon, seed=20261130, start_at=start_at)
        assert report['passed'] is True
        assert report['horizon'] == horizon
        assert report['skipped_intermediate_events'] == 0
        assert report['pending_event_count'] == 0
        assert report['due_event_count'] == report['executed_event_count']
        assert report['monotonic_regressions'] == 0
        assert report['cold_restarts'] >= 1
        assert report['clock_rollbacks'] >= 1
        assert report['clock_forward_jumps'] >= 1
        assert report['missed_catchups'] >= 1
        assert report['timezone_switches'] >= 1
        assert report['maintenance_cycles']['health_probe'] >= HORIZON_SECONDS[horizon] // 600
        assert report['maintenance_cycles']['idle_zero_token_cycles'] >= 1
        assert report['maintenance_cycles']['deduplicated_count'] >= 1
        oracle = report['oracle']
        assert oracle['passed'] is True
        assert oracle['silent_loss'] == 0
        assert oracle['duplicate_external_effects'] == 0
        assert oracle['cross_identity_leaks'] == 0
        assert oracle['unauthorized_effects'] == 0
        assert oracle['core_integrity'] == 'ok'
        assert oracle['control_integrity'] == 'ok'
        assert oracle['tenants_verified'] == 3
        if horizon == '30d':
            assert report['month_rollovers'] >= 1

    def test_l02_virtual_endurance_365d_dst_and_year_rollover(self):
        report = run_virtual_endurance(
            '365d',
            seed=20261130,
            start_at=datetime(2026, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            timezone_name='America/New_York',
        )
        assert report['passed'] is True
        assert report['skipped_intermediate_events'] == 0
        assert report['due_event_count'] == report['executed_event_count']
        assert report['maintenance_cycles']['health_probe'] >= 52560
        assert report['maintenance_cycles']['upstream_delta'] >= 8760
        assert report['maintenance_cycles']['regression_check'] >= 365
        assert report['day_rollovers'] >= 365
        assert report['month_rollovers'] == 12
        assert report['year_rollovers'] == 1
        # Both 2026-03-08 (spring-forward) and 2026-11-01 (fall-back) DST transitions must be observed.
        dst_dates = {entry['utc'][:10] for entry in report['dst_transitions_observed']}
        assert '2026-03-08' in dst_dates
        assert '2026-11-01' in dst_dates
        assert report['oracle']['passed'] is True
        assert report['oracle']['silent_loss'] == 0
        assert report['oracle']['duplicate_external_effects'] == 0
        assert report['oracle']['cross_identity_leaks'] == 0

    def test_l02_focused_dst_spring_forward_and_fall_back_windows(self):
        spring = run_virtual_endurance(
            '24h',
            seed=101,
            start_at=datetime(2026, 3, 8, 0, 0, 0, tzinfo=timezone.utc),
            timezone_name='America/New_York',
        )
        assert spring['passed'] is True
        assert any(e['utc'].startswith('2026-03-08') for e in spring['dst_transitions_observed'])

        fall = run_virtual_endurance(
            '24h',
            seed=102,
            start_at=datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc),
            timezone_name='America/New_York',
        )
        assert fall['passed'] is True
        assert any(e['utc'].startswith('2026-11-01') for e in fall['dst_transitions_observed'])

    def test_l03_stress_and_fault_matrix_with_deterministic_seed(self):
        r1 = run_stress_matrix(task_space_counts=(1, 4, 8, 16), seed=20261130)
        assert r1['passed'] is True
        assert [c['task_spaces'] for c in r1['concurrency_results']] == [1, 4, 8, 16]
        assert all(c['passed'] for c in r1['concurrency_results'])

        expected_scenarios = {
            'clean_control',
            'burst_backlog',
            'network_drop',
            'rate_limit_quota_exhaustion',
            'oauth_token_expiry',
            'simulated_process_crash_cold_restart',
            'disk_log_pressure_guard',
            'sqlite_lock_contention',
            'duplicate_out_of_order_receipts',
            'half_commit_recovery',
            'interrupted_update',
            'second_fault_injection',
        }
        assert set(r1['scenarios']) == expected_scenarios
        assert all(r1['scenarios'][k]['passed'] for k in expected_scenarios)
        assert r1['silent_loss'] == 0
        assert r1['duplicate_external_effects'] == 0
        assert r1['cross_identity_leaks'] == 0
        assert r1['unauthorized_effects'] == 0
        assert r1['unknown_reconciled_before_replay'] is True
        assert r1['safe_wait_counted_as_business_completion'] is False

    def test_l04_real_unaccelerated_soak_and_honest_partial_gates(self):
        tmp_path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        out_file = tmp_path / 'soak_l04.json'
        report = run_real_soak(duration_seconds=1.1, output_path=out_file, sample_interval_seconds=0.25)
        assert out_file.is_file()
        persisted = json.loads(out_file.read_text(encoding='utf-8'))
        assert persisted['passed'] is True
        assert persisted['mode'] == 'REAL_UNACCELERATED_SOAK'
        assert persisted['actual_duration_seconds'] >= 1.0
        assert persisted['sample_count'] >= 3
        assert persisted['trends']['rss_peak_bytes'] > 0
        assert persisted['ops_completed'] >= 1
        assert persisted['throughput_ops_per_sec'] > 0
        assert persisted['r18_02_24h_status'] == 'PARTIAL_OBSERVED'
        assert persisted['b18_09_72h_status'] == 'PARTIAL_OBSERVED'
        assert persisted['virtual_days_not_substituted_for_real_gates'] is True


def load_tests(_loader, tests, _pattern):
    # Keep the module-level locator used by the KB proof registry.
    tests.addTest(unittest.FunctionTestCase(test_l01_system_and_virtual_clock_contracts_and_dst))
    return tests
