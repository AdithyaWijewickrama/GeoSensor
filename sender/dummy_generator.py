"""Generates synthetic geophone samples: quiet baseline noise, with optional
injected 'events' -- a burst of amplified noise with a sharp onset and a
decaying tail, shaped to look like an impulsive impact rather than a plain
amplitude jump, so it exercises the same variance/peak-amplitude/STA-LTA
features the real detector scores on.

All voltages are in millivolts (mV), matching the ingestion API and the
web dashboard. The constants below were fit from real recorded geophone
CSVs (timestamp,raw,voltage columns, voltage in volts): a robust (MAD-based)
baseline noise level of ~1.2 mV, with occasional excursions up to
50-120 mV, at an observed sample spacing of ~5.4 ms (~185 Hz).
"""
import math
import random

SAMPLE_RATE_HZ = 185.0        # matches the real sensor's observed rate (~5.4ms/sample)
BASELINE_RMS_MV = 1.2         # ~1.2 mV, matching the real sensor's quiet-baseline noise floor
JITTER_MS = 1.5               # small per-sample timing jitter, matching the real logger


class DummyGenerator:
    """Produces (t_ms, v_mv) samples one at a time at roughly SAMPLE_RATE_HZ.
    Values are voltages in millivolts (mV).
    """

    def __init__(self, start_ms, sample_rate_hz=SAMPLE_RATE_HZ, baseline_rms=BASELINE_RMS_MV, seed=None):
        """
        Initializes the DummyGenerator.

        Args:
            start_ms (float): The starting timestamp in milliseconds.
            sample_rate_hz (float): The target sampling rate in Hz.
            baseline_rms (float): The RMS baseline noise, in millivolts (mV).
            seed (int, optional): Random seed for reproducibility.
        """
        self.t_ms = start_ms
        self.dt_ms = 1000.0 / sample_rate_hz
        self.baseline_rms = baseline_rms
        self.rng = random.Random(seed)
        self._event = None  # {'remaining': int, 'total': int, 'amplitude': float}

    def trigger_event(self, amplitude_multiplier=80.0, duration_s=2.0):
        """
        Schedules a synthetic impulsive event, starting on the next sample.
        With the default baseline of ~1.2 mV, the default multiplier of 80x
        produces peaks around 90-100 mV, matching real recorded impacts.

        Args:
            amplitude_multiplier (float): How many times the baseline RMS the event peak should be.
            duration_s (float): The total duration of the event in seconds.
        """
        samples_per_second = 1000.0 / self.dt_ms
        n = max(1, round(duration_s * samples_per_second))
        self._event = {'remaining': n, 'total': n, 'amplitude': amplitude_multiplier}

    def next_sample(self):
        """
        Generates the next (t_ms, v) sample and advances the internal clock.

        Returns:
            tuple: A (timestamp_ms, voltage_mv) tuple.
        """
        v = self.rng.gauss(0, self.baseline_rms)
        if self._event and self._event['remaining'] > 0:
            progress = 1.0 - (self._event['remaining'] / self._event['total'])
            envelope = math.exp(-4.0 * progress)  # sharp onset, decays across the event's duration
            v += self.rng.gauss(0, self.baseline_rms * self._event['amplitude']) * envelope
            self._event['remaining'] -= 1
            if self._event['remaining'] <= 0:
                self._event = None
        t = self.t_ms
        self.t_ms += self.dt_ms + self.rng.uniform(-JITTER_MS, JITTER_MS)
        return t, v

    def next_batch(self, n_samples):
        """
        Generates a batch of n_samples.

        Args:
            n_samples (int): The number of samples to generate.

        Returns:
            list: A list of (timestamp_ms, voltage) tuples.
        """
        return [self.next_sample() for _ in range(n_samples)]