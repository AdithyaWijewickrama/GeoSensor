"""Generates synthetic geophone samples: quiet baseline noise, with optional
injected 'events' -- a burst of amplified noise with a sharp onset and a
decaying tail, shaped to look like an impulsive impact rather than a plain
amplitude jump, so it exercises the same variance/peak-amplitude/STA-LTA
features the real detector scores on.
"""
import math
import random

SAMPLE_RATE_HZ = 194.0        # matches the real sensor's observed rate
BASELINE_RMS_V = 0.0000235    # ~23 microvolts, matching the real quiet baseline
JITTER_MS = 1.5               # small per-sample timing jitter, matching the real logger


class DummyGenerator:
    """Produces (t_ms, v) samples one at a time at roughly SAMPLE_RATE_HZ."""

    def __init__(self, start_ms, sample_rate_hz=SAMPLE_RATE_HZ, baseline_rms=BASELINE_RMS_V, seed=None):
        self.t_ms = start_ms
        self.dt_ms = 1000.0 / sample_rate_hz
        self.baseline_rms = baseline_rms
        self.rng = random.Random(seed)
        self._event = None  # {'remaining': int, 'total': int, 'amplitude': float}

    def trigger_event(self, amplitude_multiplier=80.0, duration_s=2.0):
        """Schedules a synthetic impulsive event, starting on the next sample."""
        samples_per_second = 1000.0 / self.dt_ms
        n = max(1, round(duration_s * samples_per_second))
        self._event = {'remaining': n, 'total': n, 'amplitude': amplitude_multiplier}

    def next_sample(self):
        """Returns (t_ms, v) for the next sample and advances the internal clock."""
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
        """Returns a list of n_samples (t_ms, v) tuples."""
        return [self.next_sample() for _ in range(n_samples)]
