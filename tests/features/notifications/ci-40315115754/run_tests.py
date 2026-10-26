"""Actual current combined Core/consumer, synthetic transport only; no network."""
import socket
import sys
import unittest
from unittest.mock import patch

NAMES = (
    'core.tests.test_ui26_notifications',
    'adapters.tests.test_share_intake_apply.ApplyTest',
    'adapters.p34_host.tests.test_g2_identity_boundary',
    'sre.tests.test_notify_backend.SensitiveApprovalArchiveTests',
    'adapters.lark_status.tests.test_wecom_brief_render',
)

BOUNDARIES = (
    'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.ConsumerTests.test_ambiguous_acks_are_unknown_and_never_retried_after_reconstruction',
    'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.ConsumerTests.test_dedupe_survives_restart_and_expires_after_24h',
    'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.ConsumerTests.test_sensitive_success_redacts_archived_envelope_and_receipt',
    'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.ConsumerTests.test_sensitive_retry_exhaustion_redacts_failed_envelope',
    'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.ConsumerTests.test_sensitive_crash_recovery_redacts_delivery_unknown_archive',
    'deploy.hermes.plugins.wecom_outbox.tests.test_consumer.RecoveryTests.test_send_exception_is_unknown_without_retry_and_has_no_secrets',
)

if __name__ == '__main__':
    with patch.object(socket.socket, 'connect', side_effect=AssertionError('offline fixture: network forbidden')), \
         patch.object(socket, 'getaddrinfo', side_effect=AssertionError('offline fixture: DNS forbidden')):
        suite = unittest.defaultTestLoader.loadTestsFromNames(BOUNDARIES if '--boundaries' in sys.argv else NAMES)
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() else 1)
