"""The geophone digital twin: one virtual sensor that runs inside the Django process.

It produces samples exactly the way the field logger does (via the fitted
models in sender/), either synthesised live or replayed from recorded CSVs,
and can have events injected into either stream on demand. Every sample is

  - kept in a short display buffer the dashboard polls,
  - run through an on-board amplitude trigger, and
  - optionally forwarded in batches to a processing server (GeoPhone's
    /api/live/ingest/), with the X-Device-Key header taken from the server's
    own environment so the key never reaches a browser.
"""
import collections
import csv
import datetime as dt
import math
import os
import queue
import sys
import threading
import time
import types

import numpy as np
import requests
from django.conf import settings

SENDER_DIR = os.path.join(settings.BASE_DIR, 'sender')
if SENDER_DIR not in sys.path:
    sys.path.insert(0, SENDER_DIR)

import event_synth  # noqa: E402
from dummy_generator import DummyGenerator  # noqa: E402

from concurrent.futures import Future  # noqa: E402

from geosensor import library, stored  # noqa: E402
from geosensor.detection import DEFAULT_THRESHOLD_MV, MERGE_MS  # noqa: E402

TICK_S = 0.1                # how often the twin produces samples
DISPLAY_SECONDS = 120.0     # stream time kept for the dashboard
INITIAL_SECONDS = 20.0      # what a fresh dashboard gets on its first poll
MAX_POLL_SAMPLES = 40_000
SEND_QUEUE_BATCHES = 30
MAX_FILE_GAP_MS = 5_000.0   # longer gaps between replayed files (other days, missing data) are closed up
REPLAY_SPEEDS = (0.25, 0.5, 1, 2, 5, 10, 30)


def _now_ms():
    return time.time() * 1000.0


def _parse_ts_ms(text):
    """Logger timestamps are naive wall-clock text; treat them as UTC so the spacing is exact."""
    t = dt.datetime.fromisoformat(text.strip())
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    return t.timestamp() * 1000.0


def _format_ts(ms):
    return dt.datetime.fromtimestamp(ms / 1000.0, tz=dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3]


def load_recording(path, lsb_volts, nominal_dt_ms):
    """Reads a logger CSV (or a similar one) into (orig_t_ms or None, mV) arrays.

    Uses the `voltage` column (volts); falls back to `raw` ADC counts. Files
    without usable timestamps get the logger's mean spacing.
    """
    with open(path, newline='', encoding='utf-8-sig', errors='replace') as f:
        reader = csv.reader(f)
        header = [h.strip().lower() for h in next(reader, [])]
        t_col = next((i for i, h in enumerate(header) if 'time' in h or h == 't'), None)
        v_col = next((i for i, h in enumerate(header) if h in ('voltage', 'volt', 'v')), None)
        if v_col is None:
            v_col = next((i for i, h in enumerate(header) if 'volt' in h), None)
        raw_col = header.index('raw') if 'raw' in header else None
        if v_col is None and raw_col is None:
            raise ValueError(f'{os.path.basename(path)}: no voltage or raw column')
        times, values = [], []
        for row in reader:
            try:
                if v_col is not None and v_col < len(row) and row[v_col].strip():
                    mv = float(row[v_col]) * 1000.0
                else:
                    mv = float(row[raw_col]) * lsb_volts * 1000.0
            except (ValueError, IndexError, TypeError):
                continue
            t = None
            if t_col is not None and t_col < len(row):
                try:
                    t = _parse_ts_ms(row[t_col])
                except ValueError:
                    t = None
            times.append(t)
            values.append(mv)
    if not values:
        raise ValueError(f'{os.path.basename(path)}: no samples')
    if any(t is None for t in times):
        times = [i * nominal_dt_ms for i in range(len(values))]
        has_clock = False
    else:
        has_clock = True
    order = np.argsort(np.asarray(times), kind='stable')
    return np.asarray(times)[order], np.asarray(values)[order], has_clock


class ReplayReader:
    """Plays a list of recordings back to back on one continuous replay clock (ms from the start).

    Within a file the logger's own sample spacing is kept exactly. Between
    files the real gap is kept when it is short (the logger's ~0.5 s file
    switch); longer gaps are closed up to the logger's usual switch time.
    """

    def __init__(self, files, lsb_volts, nominal_dt_ms, file_gap_ms):
        self.files = files                  # [{'id', 'name', 'path'}]
        self.lsb = lsb_volts
        self.dt = nominal_dt_ms
        self.file_gap_ms = file_gap_ms
        self.index = -1
        self.loops = 0
        self._t = self._v = None
        self._pos = 0
        self._offset = 0.0                  # replay_ms = orig_ms + offset for the open file
        self._last_rt = -nominal_dt_ms
        self._last_orig = None
        self.has_clock = False
        self.errors = []
        self._next = None                   # (index, Future) of a stored batch being fetched ahead

    def _read(self, f):
        if f.get('source') == stored.SOURCE:
            return stored.load(f, self.lsb)
        return load_recording(f['path'], self.lsb, self.dt)

    def _fetch(self, index):
        """Starts fetching file `index` in the background (stored batches come over the network)."""
        fut = Future()

        def run():
            try:
                fut.set_result(self._read(self.files[index]))
            except BaseException as exc:  # handed to whoever opens the file
                fut.set_exception(exc)
        threading.Thread(target=run, daemon=True).start()
        self._next = (index, fut)

    def _ready(self, index):
        """False while stored batch `index` is still on its way (its fetch starts here if
        needed), so the replay thread tries again next tick instead of waiting under the lock."""
        if index >= len(self.files) or self.files[index].get('source') != stored.SOURCE:
            return True
        if not self._next or self._next[0] != index:
            self._fetch(index)
        return self._next[1].done()

    def _load(self, index):
        pending, self._next = self._next, None
        result = pending[1].result() if pending and pending[0] == index else self._read(self.files[index])
        if index + 1 < len(self.files) and self.files[index + 1].get('source') == stored.SOURCE:
            self._fetch(index + 1)
        return result

    @property
    def current(self):
        return self.files[self.index] if 0 <= self.index < len(self.files) else None

    def file_progress(self):
        if self._v is None or not len(self._v):
            return 0.0
        return self._pos / len(self._v)

    def recorded_time(self):
        """Original logger time of the next sample, if the file has a clock."""
        if self._t is None or not self.has_clock or self._pos >= len(self._t):
            return None
        return _format_ts(self._t[self._pos])

    def _open(self, index):
        while index < len(self.files):
            try:
                t, v, has_clock = self._load(index)
            except (OSError, ValueError) as exc:
                self.errors.append(str(exc))
                index += 1
                continue
            gap = self.file_gap_ms
            if has_clock and self._last_orig is not None:
                real = t[0] - self._last_orig
                if 0 < real <= MAX_FILE_GAP_MS:
                    gap = real
            self._offset = self._last_rt + gap - t[0]
            self._t, self._v, self.has_clock = t, v, has_clock
            self._pos = 0
            self.index = index
            return True
        self.index = len(self.files)
        self._t = self._v = None
        return False

    def seek(self, index):
        """Jumps to the start of file `index` (keeps the replay clock running forward)."""
        self._last_orig = None
        return self._open(max(0, min(index, len(self.files) - 1)))

    def restart(self):
        self.loops += 1
        self._last_orig = None
        return self._open(0)

    def done(self):
        return self.index >= len(self.files)

    def read_until(self, replay_ms):
        """Returns (replay_ms array, mV array) of every sample due by replay_ms, crossing file boundaries."""
        out_t, out_v = [], []
        if self.index == -1:
            if not self._ready(0):
                return np.zeros(0), np.zeros(0)
            self._open(0)
        while self._v is not None:
            rt = self._t[self._pos:] + self._offset
            n = int(np.searchsorted(rt, replay_ms, side='right'))
            if n:
                out_t.append(rt[:n])
                out_v.append(self._v[self._pos:self._pos + n])
                self._pos += n
                self._last_rt = float(rt[n - 1])
            if self._pos < len(self._v):
                break
            self._last_orig = float(self._t[-1]) if self.has_clock else None
            if not self._ready(self.index + 1) or not self._open(self.index + 1):
                break
        if not out_t:
            return np.zeros(0), np.zeros(0)
        return np.concatenate(out_t), np.concatenate(out_v)


class IncrementalTrigger:
    """The on-board amplitude trigger, fed chunk by chunk (same rule as geosensor.detection)."""

    def __init__(self):
        self.current = None

    def feed(self, times, values, threshold):
        """Returns (opened, closed) events: events that started in this chunk, and ones that finished."""
        opened, closed = [], []
        hits = np.nonzero(np.abs(values) > threshold)[0]
        for i in hits:
            t, a = float(times[i]), float(abs(values[i]))
            if self.current and t - self.current['end_ms'] <= MERGE_MS:
                self.current['end_ms'] = t
                self.current['peak_mv'] = max(self.current['peak_mv'], a)
                continue
            if self.current:
                closed.append(self.current)
            self.current = {'start_ms': t, 'end_ms': t, 'peak_mv': a}
            opened.append(self.current)
        if self.current and len(times) and float(times[-1]) - self.current['end_ms'] > MERGE_MS:
            closed.append(self.current)
            self.current = None
        return opened, closed


class SensorTwin:
    """A single virtual geophone. All public methods are thread-safe."""

    def __init__(self, model=None, device_id='geosensor-twin-01', location_id=1, name=None):
        self.lock = threading.RLock()
        self.model = model or load_shared_model()
        self.name = name or device_id
        self.lsb_volts = self.model['adc']['lsb_volts']
        self.full_scale = self.model['adc']['full_scale_counts']
        self.full_scale_mv = self.full_scale * self.lsb_volts * 1000.0
        self.nominal_dt_ms = event_synth.nominal_dt_ms(self.model['timing'])
        self.rng = np.random.default_rng()
        self.config = {
            'destination': default_destination(),
            'device_id': device_id,
            'location_id': location_id,
            'threshold_mv': DEFAULT_THRESHOLD_MV,
            'batch_seconds': 1.0,
            'auto_event_every_s': 0.0,
            'auto_event_types': [],
            'event_gain': 1.0,
            'replay_speed': 1.0,
            'replay_loop': False,
            # Stop the stream after this many minutes with nobody in control (0 = never).
            'idle_stop_minutes': DEFAULT_IDLE_STOP_MINUTES,
        }
        # The GeoPhone sensor the pasted key belongs to (name, device id, station...), shown
        # read-only in the Uplink panel; None while there's no key or it isn't known yet.
        self.identity = None
        # Sensor key from GeoPhone (Admin > Sensors). Kept out of `config` so it is never
        # echoed back to the browser; only a short hint is shown.
        self._sensor_key = None
        # A registered GeoPhone sensor only runs with its own key (it is "activated" by it),
        # and GeoPhone must confirm the key belongs to this sensor (expected_device_id).
        self.requires_key = False
        self.expected_device_id = None
        self.mode = 'idle'
        self.paused = False
        self._thread = None
        self._stop = threading.Event()
        self._gen = None
        self._replay = None
        self._replay_files = []
        self._overlays = []          # [(start_ms, wave_counts)] events injected into a replay
        self._pending = []           # trigger requests waiting for the next tick
        self._next_auto_s = None
        self._trigger = IncrementalTrigger()
        self._seq = 0
        self._chunks = collections.deque()   # (seq, times, values)
        self._event_seq = 0
        self._events = collections.deque(maxlen=300)
        self._log_seq = 0
        self._logs = collections.deque(maxlen=300)
        self._outgoing_t, self._outgoing_v = [], []
        self._last_flush = time.monotonic()
        self._send_q = queue.Queue(maxsize=SEND_QUEUE_BATCHES)
        self._session = requests.Session()
        self._sender = threading.Thread(target=self._send_loop, name=f'twin-sender-{device_id}', daemon=True)
        self._sender.start()
        self.stats = self._fresh_stats()
        self.link = {'sent': 0, 'failed': 0, 'dropped': 0, 'last_status': None, 'last_error': None,
                     'last_latency_ms': None, 'last_batch_id': None, 'last_sent_at': None}
        self.started_at = None
        self.log('Sensor twin ready. Pick live or replay and press start.')

    # ---- bookkeeping -------------------------------------------------------------------------

    @staticmethod
    def _fresh_stats():
        return {'samples': 0, 'rms_mv': 0.0, 'peak_mv': 0.0, 'peak_1s_mv': 0.0, 'clipped': 0,
                'rate_hz': 0.0, 'last_t_ms': None}

    def log(self, message, level='info'):
        with self.lock:
            self._log_seq += 1
            self._logs.append({'seq': self._log_seq, 'at': _now_ms(), 'level': level, 'message': message})

    def _add_event(self, kind, **fields):
        self._event_seq += 1
        ev = {'seq': self._event_seq, 'kind': kind, **fields}
        self._events.append(ev)
        return ev

    # ---- control -----------------------------------------------------------------------------

    def update_config(self, changes):
        """Applies the known keys of `changes`; returns the new config."""
        with self.lock:
            cfg = self.config
            if 'sensor_key' in changes:
                self._sensor_key = str(changes['sensor_key'] or '').strip() or None
                self.identity = changes.get('identity') if self._sensor_key else None
                if self.identity:
                    cfg['device_id'] = self.identity['device_id']
                    cfg['location_id'] = self.identity.get('location_id')
                elif not self._sensor_key and self.expected_device_id:
                    cfg['device_id'] = self.expected_device_id
                self.log('Sensor key set: GeoPhone will file the data under its registered sensor.'
                         if self._sensor_key else 'Sensor key cleared.')
            # With a key, GeoPhone decides who the sensor is and where it stands.
            if self._sensor_key:
                changes = {k: v for k, v in changes.items() if k not in ('device_id', 'location_id')}
            if 'idle_stop_minutes' in changes:
                cfg['idle_stop_minutes'] = min(1440.0, max(0.0, float(changes['idle_stop_minutes'] or 0)))
            if 'destination' in changes:
                cfg['destination'] = str(changes['destination'] or '').strip()
            if 'device_id' in changes:
                cfg['device_id'] = str(changes['device_id'] or '').strip() or 'geosensor-twin-01'
            if 'location_id' in changes:
                cfg['location_id'] = int(changes['location_id']) if changes['location_id'] not in (None, '') else None
            if 'threshold_mv' in changes:
                cfg['threshold_mv'] = max(0.0, float(changes['threshold_mv']))
            if 'batch_seconds' in changes:
                cfg['batch_seconds'] = min(10.0, max(0.2, float(changes['batch_seconds'])))
            if 'auto_event_every_s' in changes:
                cfg['auto_event_every_s'] = max(0.0, float(changes['auto_event_every_s'] or 0))
                self._next_auto_s = None
            if 'auto_event_types' in changes:
                known = set(event_synth.event_types(self.model))
                cfg['auto_event_types'] = [t for t in (changes['auto_event_types'] or []) if t in known]
            if 'event_gain' in changes:
                cfg['event_gain'] = min(100.0, max(0.01, float(changes['event_gain'])))
            if 'replay_speed' in changes:
                cfg['replay_speed'] = min(60.0, max(0.1, float(changes['replay_speed'])))
            if 'replay_loop' in changes:
                cfg['replay_loop'] = bool(changes['replay_loop'])
            return self.public_config()

    def test_link(self, url):
        return test_destination(url, self._sensor_key)

    def public_config(self):
        """The config for the browser, with the sensor key reduced to a hint."""
        with self.lock:
            out = dict(self.config)
            key = self._sensor_key
            out['sensor_key_hint'] = (hint_for(key) if len(key) > 12 else 'set') if key else None
            out['identity'] = self.identity
            return out

    def _require_key(self):
        if self.requires_key and not self._sensor_key:
            raise ValueError("Paste this sensor's key from GeoPhone (Admin › Sensors) to activate it.")

    def start_live(self):
        self._require_key()
        with self.lock:
            self._stop_thread()
            self._reset_stream()
            self._gen = DummyGenerator(start_ms=_now_ms(), model=self.model, units='mV')
            self.mode = 'live'
            self.log(f"Live sensor started: {self._gen.fs_hz:.1f} Hz mean rate, logger timing and noise "
                     f"({self._gen.baseline_rms * 1000:.1f} uV RMS)", 'success')
            self._start_thread(self._run_live)

    def start_replay(self, file_ids, stored_files=None):
        """Replays the listed recordings in order. `stored_files` maps the ids of GeoPhone
        batches to their entries from stored.resolve(); other ids are library files."""
        files, missing = [], []
        for fid in file_ids:
            if fid in (stored_files or {}):
                files.append(stored_files[fid])
                continue
            try:
                path = library.resolve(fid)
            except ValueError:
                missing.append(fid)
                continue
            files.append({'id': fid, 'name': os.path.basename(path), 'path': path})
        if not files:
            raise ValueError('choose at least one CSV file to replay')
        self._require_key()
        with self.lock:
            self._stop_thread()
            self._reset_stream()
            self._replay_files = files
            self._replay = ReplayReader(files, self.lsb_volts, self.nominal_dt_ms,
                                        self.model['timing']['file_gap_ms'])
            self.mode = 'replay'
            self.log(f'Replaying {len(files)} recording(s) at {self.config["replay_speed"]:g}x', 'success')
            if missing:
                self.log(f'Skipped {len(missing)} file(s) that no longer exist', 'warning')
            self._start_thread(self._run_replay)

    def stop(self):
        with self.lock:
            was = self.mode
            self._stop_thread()
            self._flush(force=True)
            self.mode = 'idle'
            self.paused = False
            if was != 'idle':
                self.log('Sensor stopped.', 'warning')

    def _deactivate(self, reason):
        """GeoPhone refused the key: stop sending, forget the key, and say why. Called with the lock
        held from the sender thread, so it signals the stream thread instead of joining it."""
        self._sensor_key = None
        self.identity = None
        if self.expected_device_id:
            self.config['device_id'] = self.expected_device_id
        self._stop.set()
        self._thread = None
        self.mode = 'idle'
        self.paused = False
        self._outgoing_t, self._outgoing_v = [], []
        while True:
            try:
                self._send_q.get_nowait()
            except queue.Empty:
                break
        self.link['last_error'] = reason
        self.log(f'{reason} The sensor was stopped; paste the right key to activate it.', 'error')

    def set_paused(self, paused):
        with self.lock:
            if self.mode != 'replay':
                return
            self.paused = bool(paused)
            self.log('Replay paused.' if self.paused else 'Replay resumed.')

    def seek(self, index):
        with self.lock:
            if self.mode != 'replay' or not self._replay:
                raise ValueError('nothing is replaying')
            self._replay.seek(int(index))
            self.log(f'Jumped to {self._replay.current["name"]}')

    def trigger(self, event_type, gain=None, duration_s=None):
        """Queues an event; it starts on the next tick of whichever stream is running."""
        known = event_synth.event_types(self.model) + ['random']
        if event_type not in known:
            raise ValueError(f'unknown event type {event_type!r}')
        with self.lock:
            if self.mode == 'idle':
                raise ValueError('start the sensor first')
            self._pending.append({'type': event_type,
                                  'gain': float(gain) if gain else self.config['event_gain'],
                                  'duration_s': float(duration_s) if duration_s else None,
                                  'source': 'manual'})

    def _start_thread(self, target):
        self._stop.clear()
        self.started_at = _now_ms()
        self._thread = threading.Thread(target=target, name=f'twin-{self.mode}', daemon=True)
        self._thread.start()

    def _stop_thread(self):
        t = self._thread
        if t and t.is_alive() and t is not threading.current_thread():
            self._stop.set()
            self.lock.release()
            try:
                t.join(timeout=2)
            finally:
                self.lock.acquire()
        self._thread = None

    def _reset_stream(self):
        self._gen = None
        self._replay = None
        self._overlays = []
        self._pending = []
        self._next_auto_s = None
        self._trigger = IncrementalTrigger()
        self._chunks.clear()
        self._outgoing_t, self._outgoing_v = [], []
        self._last_flush = time.monotonic()
        self.stats = self._fresh_stats()
        self.paused = False

    # ---- the two streams ---------------------------------------------------------------------

    def _auto_due(self):
        every = self.config['auto_event_every_s']
        if not every:
            return False
        now = time.monotonic()
        if self._next_auto_s is None:
            self._next_auto_s = now + every * float(self.rng.uniform(0.5, 1.5))
            return False
        if now < self._next_auto_s:
            return False
        self._next_auto_s = now + every * float(self.rng.uniform(0.5, 1.5))
        return True

    def _take_requests(self):
        reqs, self._pending = self._pending, []
        if self._auto_due():
            reqs.append({'type': 'random', 'gain': self.config['event_gain'], 'duration_s': None, 'source': 'auto'})
        for r in reqs:
            if r['type'] == 'random':
                allowed = self.config['auto_event_types'] or None
                r['type'] = event_synth.pick_event_type(self.rng, self.model, allowed)
        return reqs

    def _record_injection(self, info, source):
        extra = ''
        if info['type'] == 'train_passage':
            extra = f", {info['vehicles']} vehicles at {info['speed_kmh']} km/h"
        elif info.get('sub_events', 1) > 1:
            extra = f", {info['sub_events']} parts"
        peak_mv = min(info['peak_counts'], self.full_scale) * self.lsb_volts * 1000.0
        self._add_event('injected', type=info['type'], label=info['label'], source=source,
                        start_ms=info['start_ms'], end_ms=info['end_ms'], peak_mv=round(peak_mv, 4),
                        detail=extra.lstrip(', '))
        self.log(f"Injected {info['label']} ({info['type']}, {source}): {info['duration_s']:.1f}s, "
                 f"peak {peak_mv:.3g} mV{extra}", 'event')

    def _run_live(self):
        while not self._stop.wait(TICK_S):
            with self.lock:
                if self.mode != 'live' or not self._gen:
                    return
                gen = self._gen
                for r in self._take_requests():
                    info = gen.trigger_event(event_type=r['type'], gain=r['gain'], duration_s=r['duration_s'])
                    self._record_injection(info, r['source'])
                target = _now_ms()
                if gen.t_ms >= target:
                    continue
                n = max(1, int((target - gen.t_ms) / gen.grid_dt_ms) + 1)
                times, counts = gen.next_batch_counts(n)
                values = counts * self.lsb_volts * 1000.0
                self._emit(times, values)

    def _run_replay(self):
        replay_ms = 0.0
        last = time.monotonic()
        stream_t0 = _now_ms()
        while not self._stop.wait(TICK_S):
            with self.lock:
                if self.mode != 'replay' or not self._replay:
                    return
                now = time.monotonic()
                if not self.paused:
                    replay_ms += (now - last) * 1000.0 * self.config['replay_speed']
                last = now
                reader = self._replay
                for r in self._take_requests():
                    wave, info = event_synth.synthesize_episode(self.rng, self.model, r['type'], gain=r['gain'],
                                                                duration_s=r['duration_s'])
                    start = stream_t0 + max(replay_ms, reader._last_rt + self.nominal_dt_ms)
                    info = dict(info, start_ms=start, end_ms=start + wave.size * 1000.0 / self.model['fs_hz'])
                    self._overlays.append((start, wave))
                    self._record_injection(info, r['source'])
                if self.paused:
                    continue
                rt, values = reader.read_until(replay_ms)
                for err in reader.errors:
                    self.log(f'Skipped a file: {err}', 'warning')
                reader.errors.clear()
                if rt.size:
                    times = stream_t0 + rt
                    values = self._apply_overlays(times, values)
                    self._emit(times, values)
                if reader.done():
                    if self.config['replay_loop'] and reader.restart():
                        self.log('Replay reached the end; looping back to the first file.')
                        continue
                    self._flush(force=True)
                    self.log(f'Replay finished ({len(self._replay_files)} file(s)).', 'success')
                    self.mode = 'idle'
                    self._thread = None
                    return

    def _apply_overlays(self, times, values):
        """Adds injected events to replayed samples, in ADC counts, and clips like the converter."""
        if not self._overlays:
            return values
        fs = self.model['fs_hz']
        counts = values / (self.lsb_volts * 1000.0)
        keep = []
        for start, wave in self._overlays:
            idx = np.round((times - start) * fs / 1000.0).astype(np.int64)
            ok = (idx >= 0) & (idx < wave.size)
            counts = counts + np.where(ok, wave[np.clip(idx, 0, wave.size - 1)], 0.0)
            if times[-1] < start + wave.size * 1000.0 / fs:
                keep.append((start, wave))
        self._overlays = keep
        counts = np.clip(np.round(counts), -self.full_scale - 1, self.full_scale)
        return counts * self.lsb_volts * 1000.0

    # ---- output ------------------------------------------------------------------------------

    def _emit(self, times, values):
        times = np.asarray(times, dtype=float)
        values = np.asarray(values, dtype=float)
        self._seq += 1
        self._chunks.append((self._seq, times, values))
        while self._chunks and times[-1] - self._chunks[0][1][-1] > DISPLAY_SECONDS * 1000.0:
            self._chunks.popleft()
        self._update_stats(times, values)
        opened, closed = self._trigger.feed(times, values, self.config['threshold_mv'])
        for ev in opened:
            self.log(f"On-board trigger: |v| above {self.config['threshold_mv']:g} mV", 'warning')
        for ev in closed:
            self._add_event('detected', source='onboard', start_ms=ev['start_ms'], end_ms=ev['end_ms'],
                            peak_mv=round(ev['peak_mv'], 4), label='Trigger')
        self._outgoing_t.append(times)
        self._outgoing_v.append(values)
        self._flush()

    def _update_stats(self, times, values):
        s = self.stats
        s['samples'] += int(values.size)
        s['last_t_ms'] = float(times[-1])
        s['peak_mv'] = max(s['peak_mv'], float(np.max(np.abs(values))))
        s['clipped'] += int(np.count_nonzero(np.abs(values) >= self.full_scale_mv - 1e-9))
        recent_t, recent_v = self._recent(2000.0)
        if recent_v.size > 1:
            span = recent_t[-1] - recent_t[0]
            s['rate_hz'] = round((recent_v.size - 1) * 1000.0 / span, 1) if span > 0 else 0.0
            one = recent_v[recent_t >= recent_t[-1] - 1000.0]
            s['rms_mv'] = float(np.sqrt(np.mean((one - np.mean(one)) ** 2)))
            s['peak_1s_mv'] = float(np.max(np.abs(one)))

    def _recent(self, span_ms):
        ts, vs = [], []
        if not self._chunks:
            return np.zeros(0), np.zeros(0)
        end = self._chunks[-1][1][-1]
        for _, t, v in reversed(self._chunks):
            ts.append(t)
            vs.append(v)
            if t[0] <= end - span_ms:
                break
        t = np.concatenate(ts[::-1])
        v = np.concatenate(vs[::-1])
        keep = t >= end - span_ms
        return t[keep], v[keep]

    def _flush(self, force=False):
        if not self._outgoing_t:
            return
        if not force and time.monotonic() - self._last_flush < self.config['batch_seconds']:
            return
        times = np.concatenate(self._outgoing_t)
        values = np.concatenate(self._outgoing_v)
        self._outgoing_t, self._outgoing_v = [], []
        self._last_flush = time.monotonic()
        dest = self.config['destination']
        if not dest or not times.size:
            return
        payload = {
            'device_id': self.config['device_id'],
            'threshold': self.config['threshold_mv'],
            'type': 'sensor_reading',
            'source': 'geosensor-twin' if self.mode == 'live' else 'geosensor-replay',
            'samples': [{'t': round(float(t), 3), 'v': round(float(v), 6)} for t, v in zip(times, values)],
        }
        if self.config['location_id'] is not None:
            payload['location_id'] = self.config['location_id']
        try:
            self._send_q.put_nowait((dest, payload))
        except queue.Full:
            try:
                self._send_q.get_nowait()
            except queue.Empty:
                pass
            self._send_q.put_nowait((dest, payload))
            self.link['dropped'] += 1

    def _send_loop(self):
        while True:
            dest, payload = self._send_q.get()
            headers = {}
            key = self._sensor_key or getattr(settings, 'LIVE_INGEST_API_KEY', None)
            if key:
                headers['X-Device-Key'] = key
            t0 = time.monotonic()
            try:
                resp = self._session.post(dest, json=payload, headers=headers, timeout=10)
                latency = (time.monotonic() - t0) * 1000.0
                body = None
                try:
                    body = resp.json()
                except ValueError:
                    pass
                with self.lock:
                    self.link['last_status'] = resp.status_code
                    self.link['last_latency_ms'] = round(latency, 1)
                    self.link['last_sent_at'] = _now_ms()
                    if resp.ok:
                        self.link['sent'] += 1
                        self.link['last_error'] = None
                        if isinstance(body, dict):
                            self.link['last_batch_id'] = body.get('batch_id')
                            self.link['sensor'] = body.get('sensor')
                            seen = body.get('sensor') or {}
                            # A test stream with a key: GeoPhone's answer says which sensor it is.
                            if (not self.requires_key and self._sensor_key and seen.get('registered')
                                    and not self.identity):
                                self.identity = {'device_id': seen.get('device_id'),
                                                 'location_id': seen.get('location_id'),
                                                 'name': seen.get('device_id')}
                                self.config['device_id'] = seen.get('device_id')
                                self.config['location_id'] = seen.get('location_id')
                                self.log(f"GeoPhone identified the key as sensor {seen.get('device_id')}.")
                            if (self.requires_key and self._sensor_key and seen
                                    and (not seen.get('registered')
                                         or seen.get('device_id') != self.expected_device_id)):
                                self._deactivate(
                                    "GeoPhone doesn't recognise this key."
                                    if not seen.get('registered') else
                                    f"That key belongs to GeoPhone sensor {seen.get('device_id')}, not this one.")
                                continue
                            for ev in body.get('events') or []:
                                self._add_event('detected', source='server',
                                                start_ms=ev.get('start_time'), end_ms=ev.get('end_time'),
                                                peak_mv=ev.get('peak_score'),
                                                label=ev.get('predicted_label') or 'Server event',
                                                confidence=ev.get('predicted_confidence'))
                                self.log(f"Server flagged {ev.get('predicted_label') or 'an event'}"
                                         f" (score {ev.get('peak_score')})", 'event')
                    else:
                        self.link['failed'] += 1
                        hint = ' (device key missing or wrong)' if resp.status_code in (401, 403) else ''
                        self.link['last_error'] = f'HTTP {resp.status_code}{hint}'
                        if self.requires_key and resp.status_code in (401, 403) and self._sensor_key:
                            self._deactivate('GeoPhone rejected this sensor key.')
                            continue
                        self.log(f'Server answered HTTP {resp.status_code}{hint}', 'error')
            except requests.RequestException as exc:
                with self.lock:
                    self.link['failed'] += 1
                    self.link['last_status'] = None
                    self.link['last_error'] = type(exc).__name__
                    self.log(f'Could not reach {dest}: {type(exc).__name__}', 'error')

    # ---- read side ---------------------------------------------------------------------------

    def event_catalog(self):
        """The event types the twin can inject, with what they were learned from."""
        out = []
        lsb_mv = self.lsb_volts * 1000.0
        for name in event_synth.event_types(self.model):
            if name == 'train_passage':
                p = self.model['train_passage']
                out.append({'type': name, 'label': p['label'], 'description': p['description'],
                            'typical_peak_mv': None, 'source': 'Rail physics (no trains were recorded)',
                            'episodic': False})
                continue
            c = self.model['classes'][name]
            out.append({'type': name, 'label': c['label'], 'description': c['description'],
                        'typical_peak_mv': round(math.exp(c['episode_peak_counts']['mu']) * lsb_mv, 3),
                        'source': f"{c['n_episodes']} recorded episodes",
                        'episodic': c['episode'] is not None})
        return out

    def device(self):
        timing = self.model['timing']
        return {
            'adc': 'ADS1115-class, 16-bit',
            'range_mv': round(self.full_scale_mv, 1),
            'lsb_uv': round(self.lsb_volts * 1e6, 3),
            'mean_rate_hz': round(1000.0 / timing['mean_dt_ms'], 1),
            'baseline_rms_uv': round(self.model['baseline']['rms_counts_before_quantization']
                                     * self.lsb_volts * 1e6, 2),
            'model_trained': (self.model.get('trained') or {}).get('fitted_at'),
        }

    def state(self, since_seq=None, since_event=0, since_log=0):
        with self.lock:
            chunks = list(self._chunks)
            if since_seq is None or not chunks or since_seq < chunks[0][0] - 1 or since_seq > self._seq:
                end = chunks[-1][1][-1] if chunks else 0
                picked = [c for c in chunks if c[1][-1] >= end - INITIAL_SECONDS * 1000.0]
                reset = True
            else:
                picked = [c for c in chunks if c[0] > since_seq]
                reset = False
            if picked:
                t = np.concatenate([c[1] for c in picked])
                v = np.concatenate([c[2] for c in picked])
                if t.size > MAX_POLL_SAMPLES:
                    t, v = t[-MAX_POLL_SAMPLES:], v[-MAX_POLL_SAMPLES:]
                samples = {'t': np.round(t, 1).tolist(), 'v': np.round(v, 6).tolist()}
            else:
                samples = {'t': [], 'v': []}
            replay = None
            if self.mode == 'replay' and self._replay:
                r = self._replay
                cur = r.current
                replay = {
                    'files': [{'id': f['id'], 'name': f['name']} for f in self._replay_files],
                    'index': r.index,
                    'current': cur['name'] if cur else None,
                    'file_progress': round(r.file_progress(), 4),
                    'recorded_time': r.recorded_time(),
                    'loops': r.loops,
                }
            return {
                'mode': self.mode,
                'paused': self.paused,
                'started_at': self.started_at,
                'server_time': _now_ms(),
                'config': self.public_config(),
                'key_source': 'sensor' if self._sensor_key else (
                    'env' if getattr(settings, 'LIVE_INGEST_API_KEY', None) else None),
                'key_required': self.requires_key,
                'activated': bool(self._sensor_key) or not self.requires_key,
                'stats': dict(self.stats),
                'link': dict(self.link),
                'replay': replay,
                'seq': self._seq,
                'reset': reset,
                'samples': samples,
                'events': [e for e in self._events if e['seq'] > since_event],
                'event_seq': self._event_seq,
                'logs': [entry for entry in self._logs if entry['seq'] > since_log],
                'log_seq': self._log_seq,
            }


_model = None
_model_lock = threading.Lock()


def load_shared_model():
    """The fitted event model, loaded once and shared (read-only) by every sensor twin."""
    global _model
    with _model_lock:
        if _model is None:
            _model = event_synth.load_models()
        return _model


DEFAULT_IDLE_STOP_MINUTES = 5.0
IDENTITY_FIELDS = ('name', 'device_id', 'number', 'location_id', 'location_name', 'model', 'serial_number',
                   'placed_at')


def hint_for(key):
    """The same short form of a key GeoPhone shows (first 6 and last 4 characters)."""
    key = str(key).strip()
    return f'{key[:6]}…{key[-4:]}' if len(key) > 12 else '…'


def model_info():
    """Sensor facts and injectable event types; the same for every twin."""
    model = load_shared_model()
    lsb = model['adc']['lsb_volts']
    view = types.SimpleNamespace(model=model, lsb_volts=lsb,
                                 full_scale_mv=model['adc']['full_scale_counts'] * lsb * 1000.0)
    return SensorTwin.device(view), SensorTwin.event_catalog(view)


def default_destination():
    """Where a new twin sends: GEOSENSOR_DESTINATION, else GeoPhone's ingest when GEOPHONE_URL is set."""
    dest = getattr(settings, 'GEOSENSOR_DESTINATION', '') or ''
    if not dest and getattr(settings, 'GEOPHONE_URL', ''):
        dest = settings.GEOPHONE_URL.rstrip('/') + '/api/live/ingest/'
    return dest


def test_destination(url, key=None):
    """GETs the destination ingest URL to check it is reachable; returns a short report."""
    headers = {}
    key = key or getattr(settings, 'LIVE_INGEST_API_KEY', None)
    if key:
        headers['X-Device-Key'] = key
    t0 = time.monotonic()
    try:
        resp = requests.get(url, headers=headers, timeout=5)
    except requests.RequestException as exc:
        return {'ok': False, 'status': None, 'error': type(exc).__name__, 'detail': str(exc)[:200]}
    latency = round((time.monotonic() - t0) * 1000.0, 1)
    return {'ok': resp.ok, 'status': resp.status_code, 'latency_ms': latency, 'detail': resp.text[:200]}
