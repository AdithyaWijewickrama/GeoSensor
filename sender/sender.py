#!/usr/bin/env python3
"""Geophone data sender -- simulates a live geophone by sending samples to
the GeoPhone Batch Analyzer's live ingestion endpoint (/api/live/ingest/).

Examples:
    python sender.py --mode dummy --api-url http://192.168.1.20:8001 \\
        --device-id laptop-1 --event-every 30

    python sender.py --mode dummy --api-url http://192.168.1.20:8001 \\
        --device-id laptop-1 --event-every 20 --event-types natural_rockfall,footsteps

    python sender.py --mode csv --folder ./sample_csvs \\
        --api-url http://192.168.1.20:8001 --device-id laptop-1 --speed 4

    python sender.py --mode export --out-dir ./synthetic --minutes 30 --event-every 60

    python sender.py --list-events
"""
import argparse
import csv
import datetime as dt
import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests

import event_synth
from dummy_generator import DummyGenerator
from csv_replay import CsvReplaySource

BATCH_SECONDS_DEFAULT = 1.0
CSV_REPLAY_RATE_HZ = 193.0  # the real logger's mean rate; sets how many replayed samples go in a batch


def parse_args(argv=None):
    """Parses command-line arguments for dummy, CSV replay and export modes."""
    p = argparse.ArgumentParser(description='Send live geophone data to the ingestion API.')
    p.add_argument('--mode', choices=['dummy', 'csv', 'export'])
    p.add_argument('--list-events', action='store_true', help='List the event types the model can simulate, then exit')
    p.add_argument('--api-url', help='Base URL of the Django server, e.g. http://192.168.1.20:8001')
    p.add_argument('--device-id')
    p.add_argument('--location-id', type=int, default=1)
    p.add_argument('--api-key', default=None, help='Value for the X-Device-Key header, if the server requires one')
    p.add_argument('--rate-hz', type=float, default=None,
                   help="Dummy/export: force a fixed sample rate instead of the real logger's measured timing")
    p.add_argument('--batch-seconds', type=float, default=BATCH_SECONDS_DEFAULT)
    p.add_argument('--units', choices=['mV', 'V'], default='mV',
                   help='Unit of the values sent (dummy mode); the real CSVs are in V, the API default is mV')
    p.add_argument('--model', default=event_synth.DEFAULT_MODEL_PATH, help='Fitted event model (event_models.json)')
    p.add_argument('--seed', type=int, default=None, help='Random seed for reproducible output')
    # dummy / export mode
    p.add_argument('--event-every', type=float, default=None,
                   help='Seconds between automatic events, on average (default: never)')
    p.add_argument('--event-types', default='random',
                   help="Comma-separated event types to inject (see --list-events), 'random' for the "
                        "model's weighted mix, or 'pulse' for the original white-noise burst")
    p.add_argument('--event-gain', type=float, default=1.0,
                   help='Multiplies event amplitudes (1.0 = as recorded; >1 = closer to the sensor)')
    p.add_argument('--episode-seconds', type=float, default=None,
                   help='Length of episodic events (footsteps, scaling, crew activity) instead of the fitted one')
    p.add_argument('--event-amplitude', type=float, default=80.0,
                   help="'pulse' events only: peak as a multiple of the baseline noise")
    p.add_argument('--event-duration', type=float, default=2.0,
                   help="'pulse' events only: duration in seconds")
    # csv mode
    p.add_argument('--file', help='CSV mode: a single CSV file to replay')
    p.add_argument('--folder', help='CSV mode: a folder of CSV files to replay in order')
    p.add_argument('--speed', type=float, default=1.0, help='CSV mode: playback speed multiplier (2.0 = twice as fast)')
    # export mode
    p.add_argument('--out-dir', help='Export mode: folder for the one-minute CSVs and labels.csv')
    p.add_argument('--minutes', type=float, default=10.0, help='Export mode: how much data to write')
    p.add_argument('--start', default=None,
                   help="Export mode: logger-clock start time, e.g. 2026-08-02T10:00:00 (default: now)")
    args = p.parse_args(argv)
    if not args.list_events and not args.mode:
        p.error('--mode is required (or use --list-events)')
    if args.mode in ('dummy', 'csv') and (not args.api_url or not args.device_id):
        p.error(f'--mode {args.mode} needs --api-url and --device-id')
    return args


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


class EventScheduler:
    """Decides when to inject the next event: on average every `every_s`, with +/-50% jitter."""

    def __init__(self, gen, args):
        self.gen = gen
        self.every_s = args.event_every
        types = [t.strip() for t in args.event_types.split(',') if t.strip()]
        known = set(event_synth.event_types(gen.model)) | {'random', 'pulse'}
        unknown = [t for t in types if t not in known]
        if unknown:
            raise SystemExit(f"unknown event type(s) {', '.join(unknown)}; choose from {', '.join(sorted(known))}")
        self.types = types or ['random']
        self.args = args
        self.next_at = None

    def _gap(self):
        return self.every_s * float(self.gen.rng.uniform(0.5, 1.5))

    def maybe_trigger(self, now_s):
        """Injects an event if one is due at clock time now_s; returns its info or None."""
        if not self.every_s:
            return None
        if self.next_at is None:
            self.next_at = now_s + self._gap()
            return None
        if now_s < self.next_at:
            return None
        self.next_at = now_s + self._gap()
        choice = self.types[int(self.gen.rng.integers(len(self.types)))]
        return self.gen.trigger_event(
            event_type=choice,
            gain=self.args.event_gain,
            duration_s=self.args.event_duration if choice == 'pulse' else self.args.episode_seconds,
            amplitude_multiplier=self.args.event_amplitude,
        )


def _describe_event(info):
    extra = ''
    if info['type'] == 'train_passage':
        extra = f", {info['vehicles']} vehicles at {info['speed_kmh']} km/h"
    elif info.get('sub_events', 1) > 1:
        extra = f", {info['sub_events']} parts"
    return (f"{info['type']} ({info['label']}), {info['duration_s']:.1f}s, "
            f"peak {info['peak']:.3g} {info['units']}{extra}")


def make_generator(args, start_ms, units):
    """Builds the dummy generator from the command-line options."""
    model = event_synth.load_models(args.model)
    return DummyGenerator(start_ms=start_ms, sample_rate_hz=args.rate_hz, seed=args.seed, model=model, units=units)


def run_dummy(args, session):
    """Streams continuous synthetic data in real time, optionally injecting events."""
    gen = make_generator(args, time.time() * 1000.0, args.units)
    scheduler = EventScheduler(gen, args)
    batch_size = max(1, round(gen.fs_hz * args.batch_seconds))
    print(f"Sending simulated geophone data to {args.api_url} as device '{args.device_id}' "
          f"({gen.fs_hz:.1f} Hz, batches of {args.batch_seconds}s, values in {args.units}, "
          f"noise floor {gen.baseline_rms:.2g} {args.units} RMS)")
    if args.event_every:
        print(f"Injecting a {args.event_types} event every ~{args.event_every}s (gain x{args.event_gain})")
    while True:
        info = scheduler.maybe_trigger(time.monotonic())
        if info:
            print(f"  -> injecting {_describe_event(info)}")
        batch = gen.next_batch(batch_size)
        try:
            result = send_batch(session, args.api_url, args.api_key, args.device_id, args.location_id, batch)
            _report(result, len(batch))
        except requests.RequestException as exc:
            print(f"send failed: {exc}", file=sys.stderr)
        time.sleep(args.batch_seconds)


def _format_iso_ms(t_ms):
    """Epoch ms -> the logger's naive timestamp text, e.g. 2026-08-04T14:19:28.915."""
    return dt.datetime.fromtimestamp(t_ms / 1000.0, tz=dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]


def run_export(args):
    """Writes simulated data as logger-style one-minute CSVs plus a labels.csv of injected events.

    Timestamps are naive wall-clock text, like the real logger's; the start time is
    taken as given (no time zone conversion).
    """
    if not args.out_dir:
        raise SystemExit('--mode export needs --out-dir')
    os.makedirs(args.out_dir, exist_ok=True)
    start = dt.datetime.fromisoformat(args.start) if args.start else dt.datetime.now().replace(microsecond=0)
    # Treat the naive wall-clock time as UTC internally so formatting gives the same text back.
    start_ms = start.replace(tzinfo=dt.timezone.utc).timestamp() * 1000.0
    gen = make_generator(args, start_ms, 'V')
    scheduler = EventScheduler(gen, args)
    timing = gen.model['timing']
    file_ms = timing['file_seconds'] * 1000.0
    gap_ms = timing['file_gap_ms']
    end_ms = start_ms + args.minutes * 60_000.0
    lsb = gen.lsb_volts
    files = 0
    while gen.t_ms < end_ms:
        file_start = gen.t_ms
        rows = []
        while gen.t_ms - file_start < file_ms and gen.t_ms < end_ms:
            info = scheduler.maybe_trigger(gen.t_ms / 1000.0)
            if info:
                print(f"  {_format_iso_ms(info['start_ms'])}  {_describe_event(info)}")
            # Small steps near the end of a file, so few samples are dropped at the cut.
            remaining = (file_ms - (gen.t_ms - file_start)) / gen.grid_dt_ms
            times, counts = gen.next_batch_counts(max(1, min(256, int(remaining) + 1)))
            keep = times - file_start <= file_ms
            for t, c in zip(times[keep], counts[keep]):
                rows.append((_format_iso_ms(t), int(c), repr(int(c) * lsb)))
        if not rows:
            break
        # The logger names each file after its last sample, to the second.
        name = dt.datetime.fromisoformat(rows[-1][0]).strftime('%Y-%m-%d_%H-%M-%S') + '.csv'
        with open(os.path.join(args.out_dir, name), 'w', newline='\n') as f:
            f.write('timestamp,raw,voltage\n')
            f.writelines(f'{t},{c},{v}\n' for t, c, v in rows)
        files += 1
        gen.skip_ms(gap_ms)

    labels_path = os.path.join(args.out_dir, 'labels.csv')
    with open(labels_path, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['start', 'end', 'type', 'label', 'duration_s', 'peak_counts', 'peak_mV'])
        for info in gen.injected:
            w.writerow([_format_iso_ms(info['start_ms']), _format_iso_ms(info['end_ms']), info['type'],
                        info['label'], round(info['duration_s'], 2), round(min(info['peak_counts'], gen.full_scale)),
                        round(min(info['peak_counts'], gen.full_scale) * lsb * 1000.0, 4)])
    print(f"Wrote {files} CSV file(s) and {len(gen.injected)} labelled event(s) to {args.out_dir}")


def run_csv(args, session):
    """Replays one file or a folder of CSVs as a live stream, then stops."""
    paths = [args.file] if args.file else sorted(glob.glob(f"{args.folder}/*.csv"))
    if not paths:
        print('No CSV files found.', file=sys.stderr)
        sys.exit(1)
    source = CsvReplaySource(paths, speed=args.speed)
    source.rebase(time.time() * 1000.0)
    batch_size = max(1, round((args.rate_hz or CSV_REPLAY_RATE_HZ) * args.batch_seconds))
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
    """Entry point: dispatches to dummy, CSV replay or export mode based on --mode."""
    args = parse_args()
    if args.list_events:
        print(event_synth.describe(event_synth.load_models(args.model)))
        return
    session = requests.Session()
    try:
        if args.mode == 'dummy':
            run_dummy(args, session)
        elif args.mode == 'export':
            run_export(args)
        else:
            if not args.file and not args.folder:
                print('--mode csv requires --file or --folder', file=sys.stderr)
                sys.exit(1)
            run_csv(args, session)
    except KeyboardInterrupt:
        print('\nStopped.')


if __name__ == '__main__':
    main()
