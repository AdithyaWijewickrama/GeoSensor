#!/usr/bin/env python3
"""Fits the simulator's event models from recorded geophone CSVs.

Reads only the windows listed in event_catalog.json (a few percent of the
month of recordings), so it runs in about a minute, and writes
event_models.json, which the sender loads at runtime. The sender itself
never needs the raw data.

What gets fitted:
  - the logger's sample timing (distribution of ms spacings, dropouts included)
  - the quiet baseline: ADC offset, noise level and spectrum
  - per event class:
      * spectrum, as an autoregressive (Yule-Walker) filter fitted to the
        envelope-normalised waveform
      * the envelope of a sub-event (one impact, one step, one burst), aligned on
        its peak: median rise and decay shapes plus log-normal rise and decay times
      * log-normal episode peak amplitude (ADC counts)
      * episode structure: length, gaps between sub-events, how the weaker
        sub-events compare to the strongest one, and where the strongest falls

Usage:
    python sender/train_event_models.py --data "D:/Geophone Project/Geophone Data"
    python sender/train_event_models.py --data ... --plot fit_check.png

Needs numpy and pandas (plus matplotlib for --plot).
"""
import argparse
import datetime as dt
import glob
import json
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import event_synth  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
LSB_VOLTS = 0.256 / 32767   # ADS1115 at the +/-0.256 V range: voltage = raw * LSB exactly
FULL_SCALE = 32767
AR_ORDER = 16
RISE_POINTS = 16
DECAY_POINTS = 48
ENV_WINDOW_S = 0.05         # RMS window for the detection envelope
TRIGGER_FACTOR = 8.0        # a sub-event starts where the envelope exceeds this x noise floor...
RELEASE_FACTOR = 2.5        # ...and ends when it falls below this x noise floor
RELEASE_OF_PEAK = 0.05      # ...or below this fraction of its own peak, so steps and knocks separate
MAX_BACKTRACK_S = 0.3       # how far before the trigger the onset may be placed
MIN_SUB_S = 0.08
MIN_PEAK_COUNTS = 12
DEFAULT_SIGMA = 0.35        # log-normal spread used when a class has too few examples to estimate one
MAX_EPISODE_S = 120.0

# How often each type is picked when the sender injects random events.
EVENT_MIX = {
    'natural_rockfall': 0.35,
    'footsteps': 0.15,
    'residual_scaling': 0.12,
    'crew_activity': 0.10,
    'train_passage': 0.15,
    'blast': 0.05,
    'block_fall': 0.08,
}

# No trains ran past the sensor while it recorded (the line was closed for the
# rockfall works), so this is a physics model with hand-set parameters, not a
# fit. Dimensions are typical of NZ freight: Co-Co diesel locomotives (two
# three-axle bogies) and two-bogie wagons. Amplitudes are set from the
# strongest recorded on-rail knocks (crew handling reached ~20,000 counts).
TRAIN_PASSAGE = {
    'label': 'Train passage',
    'description': 'axle impacts at the consist\'s speed and axle spacing over rolling noise that swells on approach',
    'source': 'physics (uncalibrated: no train passages in the recordings)',
    'speed_kmh': {'mu': float(np.log(45.0)), 'sigma': 0.25},
    'locomotives': [1, 2],
    'wagons': [8, 30],
    'locomotive': {'length_m': 20.0, 'bogie_offset_m': 3.6, 'axles_per_bogie': 3, 'axle_spacing_m': 1.9},
    'wagon': {'length_m': 14.0, 'bogie_offset_m': 2.0, 'axles_per_bogie': 2, 'axle_spacing_m': 1.7},
    'approach_m': 150.0,
    'rolling_falloff_m': 25.0,
    'rolling_peak_counts': {'mu': float(np.log(2500.0)), 'sigma': 0.5},
    'rolling_ar_from': 'crew_activity',
    'impact_peak_counts': {'mu': float(np.log(9000.0)), 'sigma': 0.5},
    'impact_duration_s': 0.25,
    'impact_ar_from': 'blast',
}


def file_time(path):
    """File names hold (roughly) the time the logger closed the one-minute file."""
    return dt.datetime.strptime(os.path.basename(path)[:-4], '%Y-%m-%d_%H-%M-%S')


def read_csv_counts(path):
    """Returns (times as datetime64[ms], int ADC counts) for one logger CSV, or None if unreadable."""
    try:
        d = pd.read_csv(path)
    except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError):
        return None
    if d.empty or 'timestamp' not in d or ('raw' not in d and 'voltage' not in d):
        return None
    t = pd.to_datetime(d['timestamp'], format='ISO8601', errors='coerce')
    raw = pd.to_numeric(d.get('raw'), errors='coerce') if 'raw' in d else None
    volts = pd.to_numeric(d.get('voltage'), errors='coerce') if 'voltage' in d else None
    # One file was edited in Excel and its raw column holds microvolt floats; fall back to voltage.
    if raw is None or raw.abs().max() < 1 or (raw.dropna() % 1 != 0).any():
        counts = np.round(volts / LSB_VOLTS)
    else:
        counts = raw
    ok = t.notna() & counts.notna()
    return t[ok].to_numpy('datetime64[ms]'), counts[ok].to_numpy(float)


def load_window(files, start, end):
    """Samples between start and end, as a list of per-file (t_ms_float, counts) runs."""
    a, b = pd.Timestamp(start), pd.Timestamp(end)
    runs = []
    for p in files:
        ft = file_time(p)
        if ft < a.to_pydatetime() or ft > (b + pd.Timedelta(seconds=65)).to_pydatetime():
            continue
        got = read_csv_counts(p)
        if got is None:
            continue
        t, x = got
        keep = (t >= a.to_datetime64()) & (t <= b.to_datetime64())
        if keep.sum() > 10:
            runs.append((t[keep].astype('int64').astype(float), x[keep]))
    runs.sort(key=lambda r: r[0][0])
    return runs


def to_grid(runs, dt_ms):
    """Joins the runs into one sample sequence (window median removed) with nominal grid times.

    The samples are used as they are, not interpolated: 87% of spacings are 5 ms and
    interpolating onto a uniform grid would smear neighbouring samples together and
    make white noise look correlated. Treating each sample as one step of the mean
    spacing keeps the spectrum honest; the rare dropouts are too few to matter.
    """
    t = np.concatenate([r[0] for r in runs])
    x = np.concatenate([r[1] for r in runs])
    order = np.argsort(t, kind='stable')
    x = x[order]
    grid = t[order][0] + np.arange(x.size) * dt_ms
    return grid, x - np.median(x)


def moving_rms(x, n):
    """RMS over a centred window of n samples."""
    n = max(1, int(n))
    c = np.convolve(x * x, np.ones(n) / n, mode='same')
    return np.sqrt(np.maximum(c, 0.0))


def autocorr(x, p):
    """Biased autocorrelation r[0..p] summed (not averaged) so segments can be pooled."""
    x = x - x.mean()
    return np.array([np.dot(x[:x.size - k], x[k:]) for k in range(p + 1)])


def levinson(r, p):
    """Yule-Walker AR coefficients from autocorrelation r (x[n] = sum a[k] x[n-1-k] + e)."""
    a = np.zeros(p)
    err = r[0]
    for i in range(p):
        acc = r[i + 1] - np.dot(a[:i], r[i:0:-1])
        k = acc / err
        a_new = a.copy()
        a_new[i] = k
        a_new[:i] = a[:i] - k * a[:i][::-1]
        a = a_new
        err *= (1.0 - k * k)
    return a


def lognormal_fit(values, default_sigma=DEFAULT_SIGMA):
    """{'mu', 'sigma'} of log(values); uses a default spread when there are too few values to estimate it."""
    v = np.log(np.asarray(values, dtype=float))
    sigma = float(v.std(ddof=1)) if v.size >= 3 else default_sigma
    return {'mu': round(float(v.mean()), 4), 'sigma': round(max(sigma, 0.1), 4)}


def fit_timing(files, windows):
    """Distribution of integer-ms sample spacings within files (dropouts included), and the gap between files."""
    deltas, file_gaps, file_lengths = [], [], []
    for start, end, _ in windows:
        runs = load_window(files, start, end)
        for t, _x in runs:
            d = np.diff(t)
            deltas.append(d[(d > 0) & (d < 1000)])
            file_lengths.append(t[-1] - t[0])
        for (t_a, _), (t_b, _) in zip(runs, runs[1:]):
            gap = t_b[0] - t_a[-1]
            if 0 < gap < 5000:
                file_gaps.append(gap)
    d = np.concatenate(deltas).astype(int)
    values, counts = np.unique(d, return_counts=True)
    p = counts / counts.sum()
    # Drop vanishingly rare spacings so the table stays readable; renormalise.
    keep = p >= 1e-6
    values, p = values[keep], p[keep] / p[keep].sum()
    return {
        'dt_ms': [int(v) for v in values],
        'p': [round(float(q), 8) for q in p],
        'mean_dt_ms': round(float(np.dot(values, p)), 4),
        'file_seconds': round(float(np.median(file_lengths)) / 1000.0, 3),
        'file_gap_ms': round(float(np.median(file_gaps)), 1),
        'samples': int(d.size),
    }


def fit_baseline(files, windows, dt_ms):
    """ADC offset, noise level, noise spectrum and slow level modulation from quiet windows.

    Real quiet noise is not stationary: its level wanders by roughly 10% over seconds
    (wind, distant ground noise). That is fitted as a log-normal modulation of the
    noise RMS following an Ornstein-Uhlenbeck process: its spread is the variance of
    log(1 s RMS) left over after the variance expected from estimating an RMS from
    one second of samples, and its time constant comes from the lag-1 correlation of
    consecutive 1 s values.
    """
    fs = 1000.0 / dt_ms
    block = int(round(fs))
    r = np.zeros(AR_ORDER + 1)
    offsets, sq, n = [], 0.0, 0
    log_rms_var, lag1 = [], []
    for start, end, _ in windows:
        runs = load_window(files, start, end)
        if not runs:
            continue
        offsets.append(float(np.median(np.concatenate([x for _, x in runs]))))
        _, y = to_grid(runs, dt_ms)
        y = y[np.abs(y) < 8 * (1.4826 * np.median(np.abs(y)) + 0.5)]
        r += autocorr(y, AR_ORDER)
        sq += float(np.sum(y * y))
        n += y.size
        k = y.size // block
        if k > 10:
            lr = np.log(y[:k * block].reshape(k, block).std(axis=1) + 1e-9)
            log_rms_var.append(float(lr.var()))
            lag1.append(float(np.corrcoef(lr[:-1], lr[1:])[0, 1]))
    rms = float(np.sqrt(sq / n))
    sampling_var = 1.0 / (2.0 * (block - 1))
    mod_sigma = float(np.sqrt(max(np.mean(log_rms_var) - sampling_var, 0.0)))
    rho = float(np.clip(np.mean(lag1), 0.05, 0.99))
    # The recordings already carry the ADC's own rounding noise (1/12 count^2); the
    # simulator quantizes again, so take that share out of the pre-quantization noise.
    return {
        'offset_counts': round(float(np.median(offsets)), 2),
        'rms_counts': round(rms, 4),
        'rms_counts_before_quantization': round(float(np.sqrt(max(rms ** 2 - 1.0 / 12.0, 0.05))), 4),
        'ar': [round(float(c), 6) for c in levinson(r, AR_ORDER)],
        'level_modulation': {'sigma': round(mod_sigma, 4), 'time_constant_s': round(-1.0 / np.log(rho), 3)},
        'samples': int(n),
    }


def detect_sub_events(y, fs, floor):
    """Sub-events as (start, end, peak) index ranges, found with a trigger/release hysteresis.

    A sub-event triggers where the envelope exceeds TRIGGER_FACTOR x floor and ends
    once it falls below RELEASE_FACTOR x floor or RELEASE_OF_PEAK x its own peak,
    whichever is higher, so a train of footsteps splits into single steps.
    """
    env = moving_rms(y, ENV_WINDOW_S * fs)
    trigger = TRIGGER_FACTOR * floor
    release = RELEASE_FACTOR * floor
    back = int(MAX_BACKTRACK_S * fs)
    out = []
    n = env.size
    prev_end = 0
    candidates = np.flatnonzero(env > trigger)
    while candidates.size:
        i = int(candidates[0])
        start = i
        while start > prev_end and i - start < back and env[start - 1] > release:
            start -= 1
        peak_env = env[i]
        j = i
        while j < n:
            peak_env = max(peak_env, env[j])
            if env[j] < max(release, RELEASE_OF_PEAK * peak_env):
                break
            j += 1
        if j - start >= MIN_SUB_S * fs:
            peak = float(np.max(np.abs(y[start:j])))
            if peak >= MIN_PEAK_COUNTS:
                out.append((start, j, peak))
        prev_end = j
        candidates = candidates[candidates > j]
    return out, env


def peak_aligned_envelope(seg_env):
    """Splits a sub-event envelope at its peak: (rise curve, decay curve, rise samples, decay samples).

    The decay curve is sampled on a squared time axis so the fast early drop keeps its detail.
    """
    k = int(np.argmax(seg_env))
    top = seg_env[k]
    rise = seg_env[:k + 1] / top
    decay = seg_env[k:] / top
    rise_c = np.interp(np.linspace(0, 1, RISE_POINTS), np.linspace(0, 1, rise.size), rise) if rise.size > 1         else np.ones(RISE_POINTS)
    u = np.linspace(0, 1, DECAY_POINTS) ** 2
    decay_c = np.interp(u, np.linspace(0, 1, decay.size), decay) if decay.size > 1 else np.ones(DECAY_POINTS)
    return rise_c, decay_c, k, seg_env.size - k


def fit_class(name, spec, files, dt_ms, baseline_rms):
    """Fits one event class from its catalog windows."""
    fs = 1000.0 / dt_ms
    r = np.zeros(AR_ORDER + 1)
    rises, decays, rise_s, decay_s, episodes, examples = [], [], [], [], [], []
    for start, end, _note in spec['windows']:
        runs = load_window(files, start, end)
        if not runs:
            print(f'  {name}: no data for {start} - {end}', file=sys.stderr)
            continue
        grid, y = to_grid(runs, dt_ms)
        env = moving_rms(y, ENV_WINDOW_S * fs)
        floor = max(baseline_rms, float(np.percentile(env, 10)))
        subs, env = detect_sub_events(y, fs, floor)
        for s, e, peak in subs:
            rc, dc, n_rise, n_decay = peak_aligned_envelope(env[s:e])
            rises.append(rc)
            decays.append(dc)
            rise_s.append(max(n_rise, 1) / fs)
            decay_s.append(max(n_decay, 1) / fs)
            # Spectrum of the waveform itself (so the strong part dominates, not the coda),
            # with each sub-event weighted by its amplitude: a blast's main shot should set
            # the class's colour, not the dozen small bursts in its coda.
            ac = autocorr(y[s:e], AR_ORDER)
            r += ac / ac[0] * peak
        # Group sub-events into episodes.
        gap = spec['episode_gap_s'] * fs
        current = []
        for sub in subs:
            if current and sub[0] - current[-1][1] > gap:
                episodes.append(current)
                current = []
            current.append(sub)
        if current:
            episodes.append(current)
        if subs:
            # Keep the strongest sub-event of this window for the --plot check.
            s, e, _ = max(subs, key=lambda q: q[2])
            pad = int(1.0 * fs)
            examples.append(y[max(0, s - pad):e + pad])

    min_peak = spec.get('min_episode_peak_counts', 0)
    episodes = [ep for ep in episodes if max(p for _, _, p in ep) >= min_peak]
    if not rises or not episodes:
        raise SystemExit(f'class {name}: no sub-events found in its windows')

    rise_curve = np.median(np.vstack(rises), axis=0)
    decay_curve = np.median(np.vstack(decays), axis=0)
    rise_curve[-1] = decay_curve[0] = 1.0
    ep_peaks = [max(p for _, _, p in ep) for ep in episodes]
    multi = [ep for ep in episodes if len(ep) > 1]
    episode = None
    if spec['episode_gap_s'] > 0 and multi:
        spans = [(ep[-1][0] - ep[0][0]) / fs for ep in multi]
        inter = np.concatenate([np.diff([s for s, _, _ in ep]) / fs for ep in multi])
        ratios, positions = [], []
        for ep in multi:
            peaks = np.array([p for _, _, p in ep])
            top = int(np.argmax(peaks))
            ratios.extend(np.delete(peaks, top) / peaks[top])
            positions.append(round(top / (len(ep) - 1), 3))
        episode = {
            'duration_s': lognormal_fit(spans),
            'max_duration_s': round(min(MAX_EPISODE_S, float(np.max(spans)) * 1.25), 2),
            'inter_onset_s': lognormal_fit(inter),
            'other_peak_ratio': lognormal_fit(ratios),
            'max_position': positions[:60],
        }
    model = {
        'label': spec['label'],
        'description': spec['description'],
        'n_windows': len(spec['windows']),
        'n_episodes': len(episodes),
        'n_sub_events': len(rises),
        'ar': [round(float(c), 6) for c in levinson(r, AR_ORDER)],
        'sub_event': {
            'rise_curve': [round(float(v), 4) for v in rise_curve],
            'decay_curve': [round(float(v), 4) for v in decay_curve],
            'decay_curve_time': 'squared',
            'rise_s': lognormal_fit(rise_s),
            'decay_s': lognormal_fit(decay_s),
            'max_rise_s': round(float(np.max(rise_s)) * 1.5, 3),
            'max_decay_s': round(float(np.max(decay_s)) * 1.5, 3),
        },
        'episode_peak_counts': lognormal_fit(ep_peaks),
        'episode': episode,
    }
    print(f'  {name:18s} {len(episodes):4d} episodes, {len(rises):5d} sub-events, '
          f'median episode peak {np.median(ep_peaks):8.1f} counts ({np.median(ep_peaks) * LSB_VOLTS * 1e3:.3f} mV)')
    return model, examples


def plot_check(model, examples, out_path):
    """Real (left) vs synthetic (right) waveform and spectrum for each class."""
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt

    fs = model['fs_hz']
    rng = np.random.default_rng(0)
    names = event_synth.event_types(model)
    fig, axs = plt.subplots(len(names), 3, figsize=(16, 2.2 * len(names)),
                            gridspec_kw={'width_ratios': [2, 2, 1]})
    for row, name in zip(axs, names):
        real = examples.get(name)
        if real is not None:
            row[0].plot(np.arange(real.size) / fs, real, lw=0.5)
        row[0].set_title(f'{name}: recorded' if real is not None else f'{name}: no recording', loc='left', fontsize=9)
        synth, info = event_synth.synthesize_episode(rng, model, name)
        synth = np.clip(np.round(synth), -FULL_SCALE - 1, FULL_SCALE)
        row[1].plot(np.arange(synth.size) / fs, synth, lw=0.5, color='C1')
        row[1].set_title(f'{name}: synthetic ({info["sub_events"] if "sub_events" in info else info["axles"]} parts)',
                         loc='left', fontsize=9)
        for sig, colour in ((real, 'C0'), (synth, 'C1')):
            if sig is None or sig.size < 64:
                continue
            spec = np.abs(np.fft.rfft(sig * np.hanning(sig.size))) ** 2
            f = np.fft.rfftfreq(sig.size, 1 / fs)
            k = max(1, sig.size // 256)
            row[2].semilogy(f[::k], np.convolve(spec, np.ones(k) / k, 'same')[::k] / spec.max(), color=colour, lw=0.7)
        row[2].set_xlim(0, fs / 2)
    plt.tight_layout()
    plt.savefig(out_path, dpi=70)
    print(f'wrote {out_path}')


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--data', required=True, help='Folder of logger CSVs (timestamp,raw,voltage)')
    ap.add_argument('--catalog', default=os.path.join(HERE, 'event_catalog.json'))
    ap.add_argument('--out', default=os.path.join(HERE, 'event_models.json'))
    ap.add_argument('--plot', help='Also write a recorded-vs-synthetic comparison PNG here')
    args = ap.parse_args()

    with open(args.catalog, encoding='utf-8') as f:
        catalog = json.load(f)
    files = sorted(glob.glob(os.path.join(args.data, '*.csv')))
    if not files:
        raise SystemExit(f'no CSVs in {args.data}')

    print('timing and baseline ...')
    timing = fit_timing(files, catalog['baseline']['windows'])
    dt_ms = timing['mean_dt_ms']
    baseline = fit_baseline(files, catalog['baseline']['windows'], dt_ms)
    print(f'  {1000 / dt_ms:.2f} Hz mean rate, {timing["file_seconds"]} s files {timing["file_gap_ms"]} ms apart, offset {baseline["offset_counts"]} counts, '
          f'noise {baseline["rms_counts"]} counts RMS ({baseline["rms_counts"] * LSB_VOLTS * 1e6:.1f} uV), '
          f'level modulation {baseline["level_modulation"]}')

    print('event classes ...')
    classes, examples = {}, {}
    for name, spec in catalog['classes'].items():
        classes[name], ex = fit_class(name, spec, files, dt_ms, baseline['rms_counts'])
        if ex:
            examples[name] = max(ex, key=lambda w: np.max(np.abs(w)))

    model = {
        'version': 1,
        'trained': {
            'data': os.path.basename(os.path.normpath(args.data)),
            'catalog': os.path.basename(args.catalog),
            'fitted_at': dt.datetime.now().isoformat(timespec='seconds'),
        },
        'adc': {'lsb_volts': LSB_VOLTS, 'full_scale_counts': FULL_SCALE},
        'fs_hz': round(1000.0 / dt_ms, 4),
        'timing': timing,
        'baseline': baseline,
        'classes': classes,
        'train_passage': TRAIN_PASSAGE,
        'event_mix': EVENT_MIX,
    }
    with open(args.out, 'w', encoding='utf-8', newline='\r\n') as f:
        json.dump(model, f, indent=1)
        f.write('\n')
    print(f'wrote {args.out}')
    if args.plot:
        plot_check(model, examples, args.plot)


if __name__ == '__main__':
    main()
