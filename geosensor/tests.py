import json
import os
import shutil
import tempfile
import time

from django.test import TestCase, Client, override_settings

from geosensor import library
from geosensor.detection import detect_events

TEST_KEY = 'test-device-key'


@override_settings(LIVE_INGEST_API_KEY=TEST_KEY)
class IngestEndpointTests(TestCase):
    """Integration tests for the GeoSensor data ingestion API endpoints."""

    def setUp(self):
        """Initializes the test client before each test case."""
        self.client = Client()

    def post(self, url, payload, key=TEST_KEY):
        headers = {'HTTP_X_DEVICE_KEY': key} if key is not None else {}
        return self.client.post(url, data=json.dumps(payload), content_type='application/json', **headers)

    def test_live_ingest_get(self):
        """Verifies that a GET request to the live ingest endpoint returns a ready status."""
        resp = self.client.get('/api/live/ingest/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('status'), 'ok')

    def test_live_ingest_post(self):
        """Verifies that a POST request with sample data is correctly processed and returns success."""
        payload = {
            'device_id': 'test-device-1',
            'samples': [
                {'t': 1000, 'v': 0.005},
                {'t': 1005, 'v': 0.85},
            ]
        }
        resp = self.post('/api/live/ingest/', payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('status'), 'success')
        self.assertEqual(data.get('device_id'), 'test-device-1')
        self.assertEqual(data.get('received_samples'), 2)
        self.assertEqual(len(data.get('events', [])), 1)

    def test_response_never_contains_the_key(self):
        resp = self.post('/api/live/ingest/', {'device_id': 'd', 'samples': [{'t': 1, 'v': 0.0}]})
        self.assertNotIn(TEST_KEY, resp.content.decode())

    def test_ingest_rejects_missing_or_wrong_key(self):
        payload = {'device_id': 'd', 'samples': [{'t': 1, 'v': 0.0}]}
        self.assertEqual(self.post('/api/live/ingest/', payload, key=None).status_code, 401)
        self.assertEqual(self.post('/api/live/ingest/', payload, key='wrong').status_code, 401)

    @override_settings(LIVE_INGEST_API_KEY=None)
    def test_ingest_open_when_no_key_configured(self):
        resp = self.post('/api/live/ingest/', {'device_id': 'd', 'samples': []}, key=None)
        self.assertEqual(resp.status_code, 200)

    def test_v1_ingest_post(self):
        """Verifies that the v1 ingest endpoint correctly processes single-value sensor readings."""
        payload = {
            'device_id': 'web-dummy-generator',
            'value': 25.4,
            'type': 'sensor_reading',
            'samples': [{'t': 2000, 'v': 25.4}]
        }
        resp = self.post('/api/v1/ingest', payload)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('status'), 'success')

    def test_frontend_dist_static_serving(self):
        """Verifies that the server correctly serves the frontend index and static assets."""
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)

        # Check favicon serving
        resp_fav = self.client.get('/favicon.svg')
        self.assertEqual(resp_fav.status_code, 200)
        self.assertIn('svg', resp_fav.headers.get('Content-Type', ''))


class DetectionTests(TestCase):
    def test_hits_close_together_are_one_event(self):
        samples = [(0, 0.0), (5, 0.5), (10, 0.0), (400, 0.9), (3000, 0.2), (3005, 0.01)]
        events = detect_events(samples, threshold=0.1)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]['start_time'], 5)
        self.assertEqual(events[0]['end_time'], 400)
        self.assertEqual(events[0]['peak_score'], 0.9)

    def test_quiet_noise_does_not_trigger(self):
        lsb_mv = 0.256 / 32767 * 1000
        samples = [(i * 5, (i % 3 - 1) * lsb_mv) for i in range(1000)]
        self.assertEqual(detect_events(samples), [])


def _write_logger_csv(folder, name, start_iso, n, value_counts=1, step_ms=5):
    import datetime as dt
    t0 = dt.datetime.fromisoformat(start_iso)
    lsb = 0.256 / 32767
    with open(os.path.join(folder, name), 'w', newline='\n') as f:
        f.write('timestamp,raw,voltage\n')
        for i in range(n):
            t = (t0 + dt.timedelta(milliseconds=i * step_ms)).isoformat(timespec='milliseconds')
            c = value_counts if i % 2 else -value_counts
            f.write(f'{t},{c},{c * lsb!r}\n')


class TwinTests(TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.uploads = tempfile.mkdtemp()
        self.settings_ctx = override_settings(GEOSENSOR_DATA_DIR=self.data, GEOSENSOR_UPLOAD_DIR=self.uploads,
                                              GEOSENSOR_DESTINATION='', LIVE_INGEST_API_KEY=None)
        self.settings_ctx.enable()
        from geosensor.twin import SensorTwin
        self.twin = SensorTwin()

    def tearDown(self):
        self.twin.stop()
        self.settings_ctx.disable()
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.uploads, ignore_errors=True)

    def wait_for(self, cond, timeout=5.0):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if cond():
                return True
            time.sleep(0.05)
        return False

    def test_live_stream_and_manual_event(self):
        self.twin.start_live()
        self.assertTrue(self.wait_for(lambda: self.twin.stats['samples'] > 50))
        self.twin.trigger('blast')
        self.assertTrue(self.wait_for(
            lambda: any(e['kind'] == 'injected' and e['type'] == 'blast' for e in self.twin.state()['events'])))
        self.assertTrue(self.wait_for(lambda: self.twin.stats['peak_mv'] > 1.0))
        state = self.twin.state()
        self.assertEqual(state['mode'], 'live')
        self.assertTrue(state['samples']['t'])
        # Later polls only return what is new.
        again = self.twin.state(since_seq=state['seq'])
        self.assertFalse(again['reset'])
        self.assertLess(len(again['samples']['t']), len(state['samples']['t']))

    def test_trigger_needs_a_running_sensor(self):
        with self.assertRaises(ValueError):
            self.twin.trigger('blast')
        self.twin.start_live()
        with self.assertRaises(ValueError):
            self.twin.trigger('not_an_event')

    def test_replay_plays_files_back_to_back_with_short_gap(self):
        _write_logger_csv(self.data, '2026-08-02_10-00-59.csv', '2026-08-02T10:00:58', 200)
        _write_logger_csv(self.data, '2026-08-05_13-00-59.csv', '2026-08-05T13:00:58', 200)
        ids = [f['id'] for d in library.listing()['days'] for f in d['files']]
        self.assertEqual(len(ids), 2)
        self.twin.update_config({'replay_speed': 30})
        self.twin.start_replay(ids)
        self.assertTrue(self.wait_for(lambda: self.twin.mode == 'idle'))
        t = self.twin.state()['samples']['t']
        self.assertEqual(len(t), 400)
        gaps = [b - a for a, b in zip(t, t[1:])]
        # Days apart in the recordings, but the replay closes that to the logger's file switch.
        self.assertLess(max(gaps), 1000)

    def test_event_injected_into_replay(self):
        _write_logger_csv(self.data, '2026-08-02_10-00-59.csv', '2026-08-02T10:00:00', 12000)
        self.twin.start_replay(['data:2026-08-02_10-00-59.csv'])
        self.assertTrue(self.wait_for(lambda: self.twin.stats['samples'] > 20))
        self.twin.trigger('natural_rockfall', gain=50)
        self.assertTrue(self.wait_for(lambda: self.twin.stats['peak_mv'] > 1.0))


    def test_sensor_key_is_kept_out_of_the_config(self):
        cfg = self.twin.update_config({'sensor_key': 'gph_abcdefghijklmnopqrstuvwxyz'})
        self.assertNotIn('sensor_key', cfg)
        self.assertEqual(cfg['sensor_key_hint'], 'gph_ab…wxyz')
        self.assertEqual(self.twin.device()['key_source'], 'sensor')
        self.assertIsNone(self.twin.update_config({'sensor_key': ''})['sensor_key_hint'])


class LibraryTests(TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.uploads = tempfile.mkdtemp()
        self.ctx = override_settings(GEOSENSOR_DATA_DIR=self.data, GEOSENSOR_UPLOAD_DIR=self.uploads)
        self.ctx.enable()

    def tearDown(self):
        self.ctx.disable()
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.uploads, ignore_errors=True)

    def test_listing_marks_files_with_logged_events(self):
        _write_logger_csv(self.data, '2026-08-06_15-27-59.csv', '2026-08-06T15:27:00', 10)
        _write_logger_csv(self.data, '2026-08-03_09-00-59.csv', '2026-08-03T09:00:00', 10)
        files = {f['name']: f for d in library.listing()['days'] for f in d['files']}
        self.assertIn('blast', files['2026-08-06_15-27-59.csv']['events'])
        self.assertEqual(files['2026-08-03_09-00-59.csv']['events'], [])

    def test_resolve_only_reaches_listed_files(self):
        for bad in ['data:../settings.py', 'data:..\\x.csv', 'other:a.csv', 'data:missing.csv', 'nonsense']:
            with self.assertRaises(ValueError):
                library.resolve(bad)

    def test_upload_and_delete(self):
        client = Client()
        from django.core.files.uploadedfile import SimpleUploadedFile
        f1 = SimpleUploadedFile('my run.csv', b'timestamp,raw,voltage\n2026-08-02T10:00:00.000,1,0.0000078\n')
        f2 = SimpleUploadedFile('notes.txt', b'hello')
        resp = client.post('/api/twin/upload/', {'files': [f1, f2]})
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual([s['id'] for s in body['saved']], ['upload:my_run.csv'])
        self.assertEqual(len(body['errors']), 1)
        resp = client.post('/api/twin/upload/delete/', json.dumps({'id': 'upload:my_run.csv'}),
                           content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(os.path.exists(os.path.join(self.uploads, 'my_run.csv')))
