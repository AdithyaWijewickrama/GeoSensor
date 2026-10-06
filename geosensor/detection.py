"""Simple amplitude trigger shared by the ingest endpoint and the sensor twin.

Samples above the threshold are grouped into one event while they keep
arriving within `merge_ms` of each other, so a 3 s blast is one event rather
than hundreds of single-sample hits.
"""

# Real quiet noise is ~1 ADC count (~8 uV) RMS and rock impacts peak around
# 0.15-1.5 mV, so 0.1 mV (~13 counts) catches impacts without firing on noise.
DEFAULT_THRESHOLD_MV = 0.1
MERGE_MS = 1000.0


def detect_events(samples, threshold=DEFAULT_THRESHOLD_MV, merge_ms=MERGE_MS):
    """Groups samples whose |v| exceeds threshold into events.

    Args:
        samples: iterable of (t_ms, v_mV) pairs, in time order.
        threshold (float): trigger level in mV.
        merge_ms (float): hits closer together than this belong to one event.

    Returns:
        list of dicts with start_time, end_time, peak_score (mV) and a label.
    """
    events = []
    current = None
    for t, v in samples:
        a = abs(v)
        if a <= threshold:
            continue
        if current and t - current['end_time'] <= merge_ms:
            current['end_time'] = t
            current['peak_score'] = max(current['peak_score'], a)
            continue
        current = {'start_time': t, 'end_time': t, 'peak_score': a}
        events.append(current)
    for ev in events:
        ev['peak_score'] = round(ev['peak_score'], 4)
        ev['predicted_label'] = 'High Vibration Anomaly'
        ev['predicted_confidence'] = 0.88
    return events
