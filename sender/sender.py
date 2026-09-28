#!/usr/bin/env python3
"""Geophone data sender -- simulates a live geophone by sending samples to
the GeoPhone Batch Analyzer's live ingestion endpoint (/api/live/ingest/).

Examples:
    python sender.py --mode dummy --api-url http://192.168.1.20:8001 \\
        --device-id laptop-1 --event-every 30

    python sender.py --mode csv --folder ./sample_csvs \\
        --api-url http://192.168.1.20:8001 --device-id laptop-1 --speed 4
"""
import argparse
import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests

from dummy_generator import DummyGenerator
from csv_replay import CsvReplaySource

BATCH_SECONDS_DEFAULT = 1.0
SAMPLE_RATE_HZ_DEFAULT = 185.0  # matches the real sensor's observed rate; values are in millivolts (mV)


def parse_args():
    """Parses command-line arguments for both dummy and CSV replay modes."""
    p = argparse.ArgumentParser(description='Send live geophone data to the ingestion API.')
    p.add_argument('--mode', choices=['dummy', 'csv'], required=True)
    p.add_argument('--api-url', required=True, help='Base URL of the Django server, e.g. http://192.168.1.20:8001')
    p.add_argument('--device-id', required=True)
    p.add_argument('--location-id', type=int, default=None)
    p.add_argument('--api-key', default=None, help='Value for the X-Device-Key header, if the server requires one')
    p.add_argument('--rate-hz', type=float, default=SAMPLE_RATE_HZ_DEFAULT)
    p.add_argument('--batch-seconds', type=float, default=BATCH_SECONDS_DEFAULT)
    # dummy mode
    p.add_argument('--event-every', type=float, default=None,
                    help='Dummy mode: seconds between automatic synthetic events (default: never)')
    p.add_argument('--event-amplitude', type=float, default=80.0,
                    help='Dummy mode: synthetic event amplitude multiplier over baseline noise')
    p.add_argument('--event-duration', type=float, default=2.0,
                    help='Dummy mode: synthetic event duration in seconds')
    # csv mode
    p.add_argument('--file', help='CSV mode: a single CSV file to replay')
    p.add_argument('--folder', help='CSV mode: a folder of CSV sender to replay in order')
    p.add_argument('--speed', type=float, default=1.0, help='CSV mode: playback speed multiplier (2.0 = twice as fast)')
    return p.parse_args()


def send_batch(session, api_url, api_key, device_id, location_id, samples):
    """POSTs one batch of (t_ms, v) samples to /api/live/ingest/ and returns the parsed response."""
    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['X-Device-Key'] = api_key
    payload = {
        'device_id': device_id,
        'samples': [{'t': t, 'v': v} for t, v in samples],
    }
    if location_id is not None:
        payload['location_id'] = location_id
    resp = session.post(f"{api_url.rstrip('/')}/api/live/ingest/", json=payload, headers=headers, timeout=10)
    resp.raise_for_status()
    return resp.json()


def _report(result, batch_len):
    """Prints a one-line status for a successfully sent batch."""
    flagged = result.get('events') or []
    suffix = f", {len(flagged)} event(s) detected" if flagged else ''
    print(f"sent {batch_len} samples (batch {result.get('batch_id')}){suffix}")
    for ev in flagged:
        label = ev.get('predicted_label') or 'unclassified'
        conf = ev.get('predicted_confidence')
        conf_str = f" ({conf * 100:.0f}%)" if conf is not None else ''
        print(f"  -> event {ev['start_time']:.0f}-{ev['end_time']:.0f}ms, score {ev['peak_score']:.1f}, predicted: {label}{conf_str}")


def run_dummy(args, session):
    """Streams continuous synthetic baseline data, optionally injecting periodic events."""
    batch_size = max(1, round(args.rate_hz * args.batch_seconds))
    gen = DummyGenerator(start_ms=time.time() * 1000.0, sample_rate_hz=args.rate_hz)
    last_event_at = time.monotonic()
    print(f"Sending dummy data to {args.api_url} as device '{args.device_id}' "
          f"({args.rate_hz}Hz, batches of {args.batch_seconds}s)")
    if args.event_every:
        print(f"Injecting a synthetic event every ~{args.event_every}s "
              f"(amplitude x{args.event_amplitude}, {args.event_duration}s long)")
    while True:
        if args.event_every and (time.monotonic() - last_event_at) >= args.event_every:
            gen.trigger_event(amplitude_multiplier=args.event_amplitude, duration_s=args.event_duration)
            last_event_at = time.monotonic()
            print('  -> injecting a synthetic event now')
        batch = gen.next_batch(batch_size)
        try:
            result = send_batch(session, args.api_url, args.api_key, args.device_id, args.location_id, batch)
            _report(result, len(batch))
        except requests.RequestException as exc:
            print(f"send failed: {exc}", file=sys.stderr)
        time.sleep(args.batch_seconds)


def run_csv(args, session):
    """Replays one file or a folder of CSVs as a live stream, then stops."""
    paths = [args.file] if args.file else sorted(glob.glob(f"{args.folder}/*.csv"))
    if not paths:
        print('No CSV sender found.', file=sys.stderr)
        sys.exit(1)
    source = CsvReplaySource(paths, speed=args.speed)
    source.rebase(time.time() * 1000.0)
    batch_size = max(1, round(args.rate_hz * args.batch_seconds))
    print(f"Replaying {len(paths)} file(s) to {args.api_url} as device '{args.device_id}' at {args.speed}x speed")
    while not source.exhausted():
        batch = source.next_batch(batch_size)
        if not batch:
            break
        try:
            result = send_batch(session, args.api_url, args.api_key, args.device_id, args.location_id, batch)
            _report(result, len(batch))
        except requests.RequestException as exc:
            print(f"send failed: {exc}", file=sys.stderr)
        time.sleep(args.batch_seconds / args.speed)
    print('Replay finished.')


def main():
    """Entry point: dispatches to dummy or CSV replay mode based on --mode."""
    args = parse_args()
    session = requests.Session()
    try:
        if args.mode == 'dummy':
            run_dummy(args, session)
        else:
            if not args.file and not args.folder:
                print('--mode csv requires --file or --folder', file=sys.stderr)
                sys.exit(1)
            run_csv(args, session)
    except KeyboardInterrupt:
        print('\nStopped.')


if __name__ == '__main__':
    main()