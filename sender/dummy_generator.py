"""Generates synthetic geophone samples that look like the real rail-side logger.

The behaviour comes from event_models.json, fitted by train_event_models.py
from the August 2026 SNL097.560km recordings:

  - timing: the logger's own sample spacing (mostly 5-6 ms, ~193 Hz on
    average, with occasional dropouts), drawn sample by sample
  - baseline: ~0.9 ADC counts RMS of noise (about 7 uV), with its spectrum and
    the slow wander of its level
  - values: integer ADC codes, clipped at the converter's full scale, turned
    into volts with the logger's exact LSB (0.256 V / 32767)
  - events: natural rockfall, block falls, blasts, residual scaling, crew
    activity, footsteps and (from rail physics, as no trains were recorded)
    train passages. See event_synth.py.

Samples come out in millivolts by default (the ingestion API's unit), or
volts with units='V'. Real events are small: a typical rock impact peaks
around 0.15 mV, footsteps around 1.5 mV, and a close blast can reach the
ADC limit of 256 mV.
"""
import math

import numpy as np

import event_synth

JITTER_MS = 1.5  # timing jitter used only when a fixed sample rate is forced


class DummyGenerator:
    """Produces (t_ms, value) samples at the logger's rate, in mV (or V)."""

    def __init__(self, start_ms, sample_rate_hz=None, baseline_rms=None, seed=None, model=None, units='mV'):
        """
        Initializes the DummyGenerator.

        Args:
            start_ms (float): Timestamp of the first sample, in epoch milliseconds.
            sample_rate_hz (float, optional): Force a fixed rate (with +/-1.5 ms jitter)
                instead of the logger's measured timing.
            baseline_rms (float, optional): Override the baseline noise RMS, in `units`.
            seed (int, optional): Random seed for reproducible output.
            model (dict, optional): A loaded event model; defaults to event_models.json.
            units (str): 'mV' (default, the ingestion API's unit) or 'V'.
        """
        if units not in ('mV', 'V'):
            raise ValueError("units must be 'mV' or 'V'")
        self.model = model or event_synth.load_models()
        self.rng = np.random.default_rng(seed)
        self.units = units
        self._scale = 1000.0 if units == 'mV' else 1.0
        adc = self.model['adc']
        self.lsb_volts = adc['lsb_volts']
        self.full_scale = adc['full_scale_counts']
        base = self.model['baseline']
        self.offset_counts = base['offset_counts']
        self.baseline_ar = base['ar']
        if baseline_rms is None:
            self.baseline_rms_counts = base['rms_counts_before_quantization']
        else:
            self.baseline_rms_counts = baseline_rms / (self.lsb_volts * self._scale)

        self.fixed_rate = sample_rate_hz is not None
        if self.fixed_rate:
            self.grid_dt_ms = 1000.0 / sample_rate_hz
        else:
            self.grid_dt_ms = event_synth.nominal_dt_ms(self.model['timing'])
        self.fs_hz = 1000.0 / self.grid_dt_ms
        # Events are synthesized at the model's rate; the grid is what we sample them on.
        self._model_fs = self.model['fs_hz']

        # The logger writes whole milliseconds.
        self.t0 = float(round(start_ms))
        self.t_ms = self.t0
        self._buf = np.zeros(0)
        self._buf_start = 0
        self._ar_state = None
        self._noise_gain = self._ar_gain(self.baseline_ar)
        # Slow wander of the noise level (log-normal, Ornstein-Uhlenbeck in log space).
        mod = base.get('level_modulation') or {'sigma': 0.0, 'time_constant_s': 1.0}
        self._mod_sigma = mod['sigma']
        self._mod_a = math.exp(-1.0 / (mod['time_constant_s'] * self.fs_hz))
        self._mod_state = np.array([self.rng.standard_normal()])
        self._overlays = []  # [start_grid_index, waveform_counts]
        self.injected = []   # info dicts of every event injected so far

    @staticmethod
    def _ar_gain(ar):
        """Scale that makes unit white noise through the AR filter come out at unit RMS."""
        impulse = np.zeros(4096)
        impulse[0] = 1.0
        h, _ = event_synth.ar_filter(impulse, ar)
        return 1.0 / math.sqrt(float(np.sum(h * h)))

    @property
    def baseline_rms(self):
        """Baseline noise RMS in the output unit."""
        return self.baseline_rms_counts * self.lsb_volts * self._scale

    def _next_grid_index(self):
        return int(round((self.t_ms - self.t0) / self.grid_dt_ms))

    def _ensure(self, last_index):
        """Extends the signal buffer (baseline noise plus any active events) through last_index."""
        have_end = self._buf_start + self._buf.size
        if last_index < have_end:
            return
        n = last_index + 1 - have_end
        white = self.rng.standard_normal(n) * self._noise_gain * self.baseline_rms_counts
        if self._mod_sigma > 0:
            drive = self.rng.standard_normal(n) * math.sqrt(1.0 - self._mod_a ** 2)
            level, self._mod_state = event_synth.ar_filter(drive, [self._mod_a], self._mod_state)
            white *= np.exp(self._mod_sigma * level - self._mod_sigma ** 2 / 2.0)
        noise, self._ar_state = event_synth.ar_filter(white, self.baseline_ar, self._ar_state)
        for start, wave in self._overlays:
            a = max(start, have_end)
            b = min(start + wave.size, have_end + n)
            if a < b:
                noise[a - have_end:b - have_end] += wave[a - start:b - start]
        self._overlays = [ov for ov in self._overlays if ov[0] + ov[1].size > have_end + n]
        self._buf = np.concatenate([self._buf, noise])

    def _resample_to_grid(self, wave):
        """Events are synthesized at the model's rate; move them onto this generator's grid if it differs."""
        if abs(self.fs_hz - self._model_fs) < 1e-6:
            return wave
        n = max(1, int(round(wave.size * self.fs_hz / self._model_fs)))
        return np.interp(np.linspace(0, wave.size - 1, n), np.arange(wave.size), wave)

    def trigger_event(self, event_type='random', gain=1.0, duration_s=None, allowed=None,
                      amplitude_multiplier=80.0):
        """
        Starts an event on the next sample and returns a description of it.

        Args:
            event_type (str): One of event_synth.event_types(model), 'random' (weighted
                by the model's event mix, limited to `allowed`), or 'pulse' (the original
                generator's white-noise burst).
            gain (float): Multiplies the event's amplitude (1.0 = as recorded).
            duration_s (float, optional): Episode length override for episodic types
                (footsteps, scaling, crew activity); the pulse's length for 'pulse'.
            allowed (iterable, optional): Types 'random' may choose from.
            amplitude_multiplier (float): 'pulse' only: peak as a multiple of baseline RMS.

        Returns:
            dict: type, label, start_ms, end_ms, duration_s, peak_counts, peak (in units), ...
        """
        if event_type == 'random':
            event_type = event_synth.pick_event_type(self.rng, self.model, allowed)
        if event_type == 'pulse':
            wave, info = event_synth.legacy_pulse(self.rng, self._model_fs, self.baseline_rms_counts,
                                                  amplitude_multiplier, duration_s or 2.0)
        elif event_type in event_synth.event_types(self.model):
            wave, info = event_synth.synthesize_episode(self.rng, self.model, event_type, gain=gain,
                                                        duration_s=duration_s)
        else:
            raise ValueError(f'unknown event type {event_type!r}; choose from '
                             f'{event_synth.event_types(self.model) + ["random", "pulse"]}')
        wave = self._resample_to_grid(wave)
        start = self._next_grid_index()
        self._overlays.append([start, wave])
        info = dict(info)
        info['start_ms'] = self.t0 + start * self.grid_dt_ms
        info['end_ms'] = info['start_ms'] + wave.size * self.grid_dt_ms
        info['peak'] = min(info['peak_counts'], self.full_scale) * self.lsb_volts * self._scale
        info['units'] = self.units
        self.injected.append(info)
        return info

    def event_active(self):
        """True while an injected event is still playing out."""
        nxt = self._next_grid_index()
        return any(start + wave.size > nxt for start, wave in self._overlays)

    def skip_ms(self, gap_ms):
        """Advances the clock without producing samples (the logger's gap between files)."""
        self.t_ms += gap_ms

    def next_batch_counts(self, n_samples):
        """Generates n_samples as (timestamps_ms, adc_counts) numpy arrays."""
        if self.fixed_rate:
            deltas = self.grid_dt_ms + self.rng.uniform(-JITTER_MS, JITTER_MS, n_samples)
        else:
            deltas = event_synth.draw_delta_ms(self.rng, self.model['timing'], n_samples)
        times = self.t_ms + np.concatenate([[0.0], np.cumsum(deltas[:-1])])
        self.t_ms = float(times[-1] + deltas[-1])
        idx = np.round((times - self.t0) / self.grid_dt_ms).astype(np.int64)
        self._ensure(int(idx[-1]))
        values = self._buf[idx - self._buf_start]
        # Keep only what later samples can still need.
        keep_from = int(idx[-1]) - self._buf_start
        self._buf = self._buf[keep_from:]
        self._buf_start += keep_from
        counts = event_synth.quantize(values, self.offset_counts, self.full_scale)
        return times, counts

    def next_batch(self, n_samples):
        """
        Generates a batch of n_samples.

        Args:
            n_samples (int): The number of samples to generate.

        Returns:
            list: A list of (timestamp_ms, value) tuples, value in mV (or V).
        """
        times, counts = self.next_batch_counts(n_samples)
        values = event_synth.counts_to_volts(counts, self.lsb_volts) * self._scale
        return list(zip(times.tolist(), values.tolist()))

    def next_sample(self):
        """
        Generates the next (t_ms, value) sample and advances the internal clock.

        Returns:
            tuple: A (timestamp_ms, value) tuple.
        """
        return self.next_batch(1)[0]
