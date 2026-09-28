"""Replays existing geophone CSV sender (timestamp,raw,voltage columns) as a
live sample stream, preserving their original relative timing but rebased
onto 'now' so a replay looks like a real live sensor rather than data from
whatever date the original file was recorded on.

The source CSVs store `voltage` in volts. This module converts to millivolts
(mV) on load so replayed samples share the same unit as the live dummy
generator and the ingestion API.
"""
import csv
from datetime import datetime, timezone

VOLTS_TO_MV = 1000.0


def _parse_timestamp_ms(ts_str):
    """Parses the CSV's ISO timestamp string into epoch milliseconds."""
    dt = datetime.fromisoformat(ts_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp() * 1000.0


def load_csv_samples(path):
    """Reads one CSV file and returns [(original_t_ms, voltage_mv), ...], sorted by time.
    The CSV's `voltage` column (volts) is converted to millivolts here.
    """
    samples = []
    with open(path, newline='') as f:
        reader = csv.DictReader(f)
        for row in reader:
            volts = float(row['voltage'])
            samples.append((_parse_timestamp_ms(row['timestamp']), volts * VOLTS_TO_MV))
    samples.sort(key=lambda s: s[0])
    return samples


class CsvReplaySource:
    """Loads one or more CSV sender and serves them back in fixed-size batches,
    with timestamps shifted so playback starts at whatever time `rebase()` is
    called with, preserving the samples' original relative spacing.
    """

    def __init__(self, paths, speed=1.0):
        """
        Initializes the CsvReplaySource.

        Args:
            paths (list): List of paths to CSV files to load.
            speed (float): Playback speed multiplier (e.g., 2.0 for double speed).
        """
        self.samples = []
        for path in sorted(paths):
            self.samples.extend(load_csv_samples(path))
        self.samples.sort(key=lambda s: s[0])
        if not self.samples:
            raise ValueError('No samples found in the given CSV file(s)')
        self._orig_start = self.samples[0][0]
        self._index = 0
        self.speed = speed
        self._play_start = None

    def rebase(self, now_ms):
        """
        Sets the wall-clock time (epoch ms) that playback should appear to start from.

        Args:
            now_ms (float): The current epoch time in milliseconds.
        """
        self._play_start = now_ms

    def next_batch(self, n_samples):
        """
        Returns up to n_samples (rebased_t_ms, voltage_mv) tuples, advancing through the file(s).

        Args:
            n_samples (int): The number of samples to retrieve.

        Returns:
            list: A list of (timestamp_ms, voltage_mv) tuples.

        Raises:
            RuntimeError: If rebase() has not been called before requesting a batch.
        """
        if self._play_start is None:
            raise RuntimeError('call rebase(now_ms) before next_batch()')
        batch = []
        for _ in range(n_samples):
            if self._index >= len(self.samples):
                break
            orig_t, v = self.samples[self._index]
            elapsed = (orig_t - self._orig_start) / self.speed
            batch.append((self._play_start + elapsed, v))
            self._index += 1
        return batch

    def exhausted(self):
        """
        Checks if every sample from the loaded file(s) has been served.

        Returns:
            bool: True if all samples have been served, False otherwise.
        """
        return self._index >= len(self.samples)