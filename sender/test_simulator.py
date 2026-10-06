"""Tests for the model-driven geophone simulator.

Run with:  python -m unittest discover -s sender
"""
import csv
import glob
import os
import sys
import tempfile
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import event_synth  # noqa: E402
import sender  # noqa: E402
from dummy_generator import DummyGenerator  # noqa: E402

MODEL = event_synth.load_models()
LSB = MODEL['adc']['lsb_volts']
FULL = MODEL['adc']['full_scale_counts']


class EventSynthTests(unittest.TestCase):
    def test_every_event_type_synthesizes_a_finite_waveform(self):
        rng = np.random.default_rng(1)
        for name in event_synth.event_types(MODEL):
            wave, info = event_synth.synthesize_episode(rng, MODEL, name)
            self.assertTrue(np.all(np.isfinite(wave)), name)
            self.assertGreater(wave.size, 4, name)
            self.assertEqual(info['type'], name)
            self.assertAlmostEqual(info['peak_counts'], float(np.max(np.abs(wave))), places=6)

    def test_gain_scales_amplitude(self):
        a, _ = event_synth.synthesize_episode(np.random.default_rng(7), MODEL, 'natural_rockfall', gain=1.0)
        b, _ = event_synth.synthesize_episode(np.random.default_rng(7), MODEL, 'natural_rockfall', gain=3.0)
        np.testing.assert_allclose(b, 3.0 * a)

    def test_ar_filter_state_continues_a_stream_without_a_seam(self):
        white = np.random.default_rng(2).standard_normal(500)
        ar = MODEL['classes']['residual_scaling']['ar']
        whole, _ = event_synth.ar_filter(white, ar)
        first, state = event_synth.ar_filter(white[:200], ar)
        second, _ = event_synth.ar_filter(white[200:], ar, state)
        np.testing.assert_allclose(np.concatenate([first, second]), whole)

    def test_random_pick_respects_allowed_types(self):
        rng = np.random.default_rng(3)
        picks = {event_synth.pick_event_type(rng, MODEL, {'footsteps', 'blast'}) for _ in range(200)}
        self.assertEqual(picks, {'footsteps', 'blast'})
        with self.assertRaises(ValueError):
            event_synth.pick_event_type(rng, MODEL, {'nope'})


class DummyGeneratorTests(unittest.TestCase):
    def test_values_are_whole_adc_codes_in_millivolts(self):
        gen = DummyGenerator(start_ms=1_785_000_000_000, seed=1)
        values = np.array([v for _, v in gen.next_batch(2000)])
        counts = values / (LSB * 1000.0)
        np.testing.assert_allclose(counts, np.round(counts), atol=1e-6)
        # Quiet baseline: about one ADC count of noise.
        self.assertLess(np.std(counts), 2.0)
        self.assertGreater(np.std(counts), 0.5)

    def test_volts_option(self):
        gen = DummyGenerator(start_ms=0, seed=1, units='V')
        gen.trigger_event('blast')
        values = np.array([v for _, v in gen.next_batch(5000)])
        self.assertLessEqual(np.max(np.abs(values)), (FULL + 1) * LSB + 1e-12)
        self.assertGreater(np.max(np.abs(values)), 1e-4)

    def test_timing_follows_the_logger(self):
        gen = DummyGenerator(start_ms=1000.4, seed=2)
        times = np.array([t for t, _ in gen.next_batch(20000)])
        dts = np.diff(times)
        self.assertEqual(times[0], 1000.0)                    # whole milliseconds
        np.testing.assert_allclose(dts, np.round(dts))
        self.assertAlmostEqual(float(np.mean(dts)), MODEL['timing']['mean_dt_ms'], delta=0.05)
        self.assertGreater(np.mean(dts == 5), 0.8)

    def test_fixed_rate_still_supported(self):
        gen = DummyGenerator(start_ms=0, sample_rate_hz=100.0, seed=3)
        times = np.array([t for t, _ in gen.next_batch(1000)])
        self.assertAlmostEqual(float(np.mean(np.diff(times))), 10.0, delta=0.2)

    def test_injected_event_appears_in_the_stream(self):
        gen = DummyGenerator(start_ms=0, seed=4)
        quiet = np.array([v for _, v in gen.next_batch(1000)])
        info = gen.trigger_event('footsteps', gain=1.0, duration_s=5.0)
        self.assertTrue(gen.event_active())
        loud = np.array([v for _, v in gen.next_batch(2000)])
        self.assertGreater(np.max(np.abs(loud)), 10 * np.max(np.abs(quiet)))
        self.assertEqual(info['label'], 'Footstep / foot traffic')
        self.assertGreater(info['end_ms'], info['start_ms'])
        self.assertEqual(gen.injected, [info])

    def test_legacy_pulse(self):
        gen = DummyGenerator(start_ms=0, seed=5)
        info = gen.trigger_event('pulse', amplitude_multiplier=80.0, duration_s=1.0)
        self.assertEqual(info['type'], 'pulse')
        self.assertAlmostEqual(info['duration_s'], 1.0, delta=0.01)

    def test_unknown_event_type(self):
        with self.assertRaises(ValueError):
            DummyGenerator(start_ms=0).trigger_event('earthquake')

    def test_seed_makes_output_reproducible(self):
        def run():
            gen = DummyGenerator(start_ms=0, seed=9)
            gen.trigger_event('random')
            return gen.next_batch(3000)
        self.assertEqual(run(), run())


class ExportTests(unittest.TestCase):
    def test_export_writes_logger_style_files_and_labels(self):
        with tempfile.TemporaryDirectory() as out:
            args = sender.parse_args(['--mode', 'export', '--out-dir', out, '--minutes', '2.5',
                                      '--event-every', '20', '--seed', '1', '--start', '2026-08-02T10:00:00'])
            sender.run_export(args)
            files = sorted(glob.glob(os.path.join(out, '2026-*.csv')))
            self.assertEqual(len(files), 3)
            with open(files[0]) as f:
                rows = list(csv.reader(f))
            self.assertEqual(rows[0], ['timestamp', 'raw', 'voltage'])
            self.assertEqual(rows[1][0], '2026-08-02T10:00:00.000')
            for ts, raw, volts in rows[1:200]:
                self.assertEqual(float(volts), int(raw) * LSB)
            # About a minute of samples per file, named after the last sample.
            self.assertGreater(len(rows), 11000)
            self.assertEqual(os.path.basename(files[0]), rows[-1][0][:19].replace('T', '_').replace(':', '-') + '.csv')
            with open(os.path.join(out, 'labels.csv')) as f:
                labels = list(csv.DictReader(f))
            self.assertGreater(len(labels), 0)
            self.assertTrue(all(lab['start'] < lab['end'] for lab in labels))


if __name__ == '__main__':
    unittest.main()
