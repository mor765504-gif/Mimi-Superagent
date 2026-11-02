"""CLI entry point for `python -m adapters.drain`.

Reads ``ASSISTHUB_SPOOL_DIR``/``ASSISTHUB_CORE_SOCKET`` from the
environment (registered keys, see ``assisthub_core.contracts.CONFIG_KEYS``);
everything else is a CLI flag with a default, never a new env var.
"""
import argparse
import os
import signal
import sys
import threading

from . import daemon


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m adapters.drain",
        description="Drain durable adapter spool files into Core over the frozen socket protocol.")
    parser.add_argument("--poll-interval", type=float, default=daemon.DEFAULT_POLL_INTERVAL,
                        help="seconds between cycles when the previous cycle completed "
                             "(default: %(default)s)")
    parser.add_argument("--batch", type=int, default=daemon.DEFAULT_BATCH_LIMIT,
                        help="max envelopes drained per source per cycle (default: %(default)s)")
    parser.add_argument("--backoff-cap", type=float, default=daemon.DEFAULT_BACKOFF_CAP,
                        help="max backoff seconds after a Core failure (default: %(default)s)")
    parser.add_argument("--once", action="store_true",
                        help="run exactly one cycle then exit (0 = drained/nothing to do, 2 = Core problem)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)

    spool_root = os.environ.get("ASSISTHUB_SPOOL_DIR")
    core_socket = os.environ.get("ASSISTHUB_CORE_SOCKET")
    if not spool_root or not core_socket:
        print("drain: ASSISTHUB_SPOOL_DIR and ASSISTHUB_CORE_SOCKET must both be set", file=sys.stderr)
        return 1

    try:
        lock_fh = daemon.acquire_lock(spool_root)
    except daemon.DrainLockHeld as exc:
        print("drain: another drainer already holds the lock (%s)" % exc, file=sys.stderr)
        return 1

    stop_event = threading.Event()

    def _handle_signal(signum, frame):
        stop_event.set()

    previous_term = signal.signal(signal.SIGTERM, _handle_signal)
    previous_int = signal.signal(signal.SIGINT, _handle_signal)
    try:
        return daemon.run_daemon(spool_root, core_socket, poll_interval=args.poll_interval,
                                 batch_limit=args.batch, backoff_cap=args.backoff_cap,
                                 once=args.once, stop_event=stop_event)
    finally:
        signal.signal(signal.SIGTERM, previous_term)
        signal.signal(signal.SIGINT, previous_int)
        lock_fh.close()


if __name__ == "__main__":
    sys.exit(main())
