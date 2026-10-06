"""Synthesizes geophone signals from the models fitted by train_event_models.py.

Everything here works in ADC counts on a uniform sample grid. The generator
turns counts into volts with the logger's exact LSB and places samples on
the logger's jittery timestamps.

Each event class is an "episode" of one or more sub-events (a single rock
impact, one footstep, one scaling-bar burst). A sub-event is coloured noise
from the class's autoregressive (AR) filter, shaped by the class's median
envelope and scaled to a peak drawn from the class's log-normal
distribution. Episode length, the gaps between sub-events and how the
other sub-events compare to the strongest one are all fitted from the
recordings too.

train_passage has no recorded examples (the line was closed during the
monitoring), so it is built from rail physics instead: axle impacts at the
speed and axle spacing of a consist, on top of rolling noise that swells as
the train approaches and fades as it leaves.
"""
import json
import math
import os

import numpy as np

DEFAULT_MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'event_models.json')


def load_models(path=DEFAULT_MODEL_PATH):
    """Reads the fitted model file written by train_event_models.py."""
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def ar_filter(white, ar, state=None):
    """Runs white noise through the all-pole filter x[n] = e[n] + sum(ar[k] * x[n-1-k]).

    `state` holds the last len(ar) outputs, newest first, so consecutive calls
    continue one stream without a seam. Returns (output, new_state).
    """
    ar = np.asarray(ar, dtype=float)
    p = ar.size
    hist = np.zeros(p) if state is None else np.asarray(state, dtype=float).copy()
    out = np.empty(white.size)
    for n, e in enumerate(white):
        x = e + float(ar @ hist) if p else e
        out[n] = x
        if p:
            hist[1:] = hist[:-1]
            hist[0] = x
    return out, hist


def coloured_noise(rng, ar, n):
    """Unit-RMS noise with the spectrum of the given AR model, warmed up so it starts stationary."""
    warm = 4 * len(ar) + 64
    x, _ = ar_filter(rng.standard_normal(n + warm), ar)
    x = x[warm:]
    rms = float(np.sqrt(np.mean(x ** 2))) or 1.0
    return x / rms


def _lognormal(rng, dist, lo=None, hi=None):
    """Draws from {'mu', 'sigma'} (natural-log parameters), optionally clamped."""
    v = float(np.exp(rng.normal(dist['mu'], dist['sigma'])))
    if lo is not None:
        v = max(lo, v)
    if hi is not None:
        v = min(hi, v)
    return v


def envelope(rng, sub, fs_hz, rise_s=None, decay_s=None):
    """The class's peak-aligned envelope: median rise shape, then median decay shape.

    Rise and decay times are drawn from the fitted log-normals unless given. The
    decay curve was sampled on a squared time axis, so it is read back on one.
    """
    if rise_s is None:
        rise_s = _lognormal(rng, sub['rise_s'], hi=sub['max_rise_s'])
    if decay_s is None:
        decay_s = _lognormal(rng, sub['decay_s'], hi=sub['max_decay_s'])
    n_rise = max(1, int(round(rise_s * fs_hz)))
    n_decay = max(2, int(round(decay_s * fs_hz)))
    rise_c = np.asarray(sub['rise_curve'], dtype=float)
    decay_c = np.asarray(sub['decay_curve'], dtype=float)
    rise = np.interp(np.linspace(0.0, 1.0, n_rise, endpoint=False), np.linspace(0.0, 1.0, rise_c.size), rise_c)
    decay = np.interp(np.linspace(0.0, 1.0, n_decay), np.linspace(0.0, 1.0, decay_c.size) ** 2, decay_c)
    return np.concatenate([rise, decay])


def sub_event(rng, cls, fs_hz, peak_counts, decay_s=None):
    """One sub-event: coloured noise under the class envelope, peaking at peak_counts."""
    env = envelope(rng, cls['sub_event'], fs_hz, decay_s=decay_s)
    x = coloured_noise(rng, cls['ar'], env.size) * env
    peak = float(np.max(np.abs(x))) or 1.0
    return x * (peak_counts / peak)


def synthesize_episode(rng, model, name, gain=1.0, duration_s=None):
    """Builds one episode of class `name` on the model's sample grid.

    Returns (waveform_counts, info). `duration_s` overrides the fitted episode
    length for episodic classes; `gain` scales every amplitude.
    """
    if name == 'train_passage':
        return synthesize_train(rng, model, gain=gain)
    cls = model['classes'][name]
    fs = model['fs_hz']
    ep = cls['episode']

    # Onsets of the sub-events within the episode.
    onsets = [0.0]
    if ep is not None:
        length = duration_s if duration_s else _lognormal(rng, ep['duration_s'], hi=ep['max_duration_s'])
        while True:
            nxt = onsets[-1] + _lognormal(rng, ep['inter_onset_s'], lo=1.0 / fs)
            if nxt > length:
                break
            onsets.append(nxt)

    # The strongest sub-event takes the episode peak; the others are scaled down from it.
    top = _lognormal(rng, cls['episode_peak_counts']) * gain
    n_sub = len(onsets)
    if ep is not None and n_sub > 1:
        position = float(rng.choice(ep['max_position']))
        top_index = min(n_sub - 1, int(round(position * (n_sub - 1))))
    else:
        top_index = 0

    pieces = []
    for i, onset in enumerate(onsets):
        peak = top if i == top_index else top * _lognormal(rng, ep['other_peak_ratio'], hi=1.0)
        pieces.append((int(round(onset * fs)), sub_event(rng, cls, fs, peak)))

    total = max(start + len(w) for start, w in pieces)
    wave = np.zeros(total)
    for start, w in pieces:
        wave[start:start + len(w)] += w
    info = {
        'type': name,
        'label': cls['label'],
        'duration_s': total / fs,
        'peak_counts': float(np.max(np.abs(wave))),
        'sub_events': n_sub,
    }
    return wave, info


def synthesize_train(rng, model, gain=1.0):
    """Physics-based train passage over a rail-clamped geophone (see module docstring)."""
    p = model['train_passage']
    fs = model['fs_hz']
    speed = _lognormal(rng, p['speed_kmh'], lo=10.0, hi=110.0) / 3.6  # m/s
    n_locos = int(rng.integers(p['locomotives'][0], p['locomotives'][1] + 1))
    n_wagons = int(rng.integers(p['wagons'][0], p['wagons'][1] + 1))

    # Axle positions along the consist (metres from the front), two bogies per vehicle.
    axles = []
    front = 0.0
    for kind, count in (('locomotive', n_locos), ('wagon', n_wagons)):
        v = p[kind]
        for _ in range(count):
            for bogie_centre in (v['bogie_offset_m'], v['length_m'] - v['bogie_offset_m']):
                for k in range(v['axles_per_bogie']):
                    shift = (k - (v['axles_per_bogie'] - 1) / 2.0) * v['axle_spacing_m']
                    axles.append(front + bogie_centre + shift)
            front += v['length_m']
    axles = np.asarray(axles)
    length_m = front

    approach = p['approach_m']
    total_s = (length_m + 2 * approach) / speed
    n = int(round(total_s * fs))
    t = np.arange(n) / fs
    # Position of the consist's front relative to the sensor (negative = still approaching).
    front_pos = -approach + speed * t

    # Rolling noise: every axle contributes, falling off with distance to the sensor.
    d0 = p['rolling_falloff_m']
    dist = front_pos[:, None] - axles[None, :]
    rolling_env = np.sum(1.0 / (1.0 + (dist / d0) ** 2), axis=1)
    rolling_env /= rolling_env.max() or 1.0
    rolling = coloured_noise(rng, model['classes'][p['rolling_ar_from']]['ar'], n) * rolling_env
    rolling *= _lognormal(rng, p['rolling_peak_counts']) / (np.max(np.abs(rolling)) or 1.0)

    # Axle impacts: one short ring-down each time an axle crosses the sensor.
    wave = rolling
    impact_cls = model['classes'][p['impact_ar_from']]
    impact_len_s = p['impact_duration_s']
    for a in axles:
        t_hit = (approach + a) / speed
        start = int(round(t_hit * fs))
        if start >= n:
            continue
        hit = sub_event(rng, impact_cls, fs, _lognormal(rng, p['impact_peak_counts']), decay_s=impact_len_s)
        end = min(n, start + len(hit))
        wave[start:end] += hit[:end - start]
    wave = wave * gain
    info = {
        'type': 'train_passage',
        'label': p['label'],
        'duration_s': total_s,
        'peak_counts': float(np.max(np.abs(wave))),
        'speed_kmh': round(speed * 3.6, 1),
        'vehicles': n_locos + n_wagons,
        'axles': int(axles.size),
    }
    return wave, info


def legacy_pulse(rng, fs_hz, baseline_rms_counts, amplitude_multiplier, duration_s):
    """The original generator's event: white noise under an exp(-4t) envelope, kept for old scripts."""
    n = max(1, int(round(duration_s * fs_hz)))
    env = np.exp(-4.0 * np.arange(n) / n)
    wave = rng.normal(0.0, baseline_rms_counts * amplitude_multiplier, n) * env
    return wave, {'type': 'pulse', 'label': 'Synthetic pulse', 'duration_s': n / fs_hz,
                  'peak_counts': float(np.max(np.abs(wave))), 'sub_events': 1}


def event_types(model):
    """Every event type the model can produce."""
    return sorted(list(model['classes']) + ['train_passage'])


def pick_event_type(rng, model, allowed=None):
    """Picks a random event type, weighted by the model's default mix."""
    mix = {k: v for k, v in model['event_mix'].items() if allowed is None or k in allowed}
    if not mix:
        raise ValueError(f'no event type in {allowed!r}; choose from {event_types(model)}')
    names = sorted(mix)
    w = np.array([mix[k] for k in names], dtype=float)
    return names[int(rng.choice(len(names), p=w / w.sum()))]


def draw_delta_ms(rng, timing, size):
    """Sample-to-sample spacings (integer ms) drawn from the logger's measured distribution."""
    p = np.asarray(timing['p'], dtype=float)
    return rng.choice(np.asarray(timing['dt_ms']), size=size, p=p / p.sum())


def nominal_dt_ms(timing):
    """Mean spacing of the measured distribution: the grid step the signal is synthesized on."""
    return float(np.dot(timing['dt_ms'], timing['p']))


def counts_to_volts(counts, lsb_volts):
    """ADC counts to volts with the logger's own scale (voltage = raw * LSB, bit for bit)."""
    return counts * lsb_volts


def quantize(signal_counts, offset_counts, full_scale):
    """Rounds to integer ADC codes and clips at the converter's limits, as the real ADC does."""
    return np.clip(np.round(signal_counts + offset_counts), -full_scale - 1, full_scale)


def describe(model):
    """One line per event type, for --list-events."""
    lines = []
    for name in event_types(model):
        if name == 'train_passage':
            p = model['train_passage']
            lines.append(f"{name:18s} {p['label']:24s} physics model (no recorded trains): {p['description']}")
            continue
        c = model['classes'][name]
        peak = math.exp(c['episode_peak_counts']['mu']) * model['adc']['lsb_volts'] * 1000
        lines.append(f"{name:18s} {c['label']:24s} {c['n_episodes']:3d} episodes / {c['n_sub_events']:4d} sub-events, "
                     f"median peak {peak:.2f} mV: {c['description']}")
    return '\n'.join(lines)
