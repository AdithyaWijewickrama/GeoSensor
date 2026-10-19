import json
import os
import shutil
import tempfile
import time
from unittest import mock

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
        self.assertEqual(self.twin.state()['key_source'], 'sensor')
        self.assertIsNone(self.twin.update_config({'sensor_key': ''})['sensor_key_hint'])


class LibraryTests(TestCase):
    def setUp(self):
        self.data = tempfile.mkdtemp()
        self.uploads = tempfile.mkdtemp()
        self.ctx = override_settings(GEOSENSOR_DATA_DIR=self.data, GEOSENSOR_UPLOAD_DIR=self.uploads, GEOPHONE_URL='')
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


def _json(client, url, data=None):
    return client.post(url, json.dumps(data or {}), content_type='application/json')


def _reset_hub():
    from geosensor import hub
    if hub._hub:
        for s in list(hub._hub.sensors.values()):
            s.twin.stop()
    hub._hub = None


@override_settings(GEOPHONE_URL='', GEOSENSOR_DESTINATION='', LIVE_INGEST_API_KEY=None)
class SensorApiLocalModeTests(TestCase):
    """Without GEOPHONE_URL there is no sign-in; sensors are local test streams."""

    def setUp(self):
        _reset_hub()
        self.client = Client()

    def tearDown(self):
        _reset_hub()

    def test_drive_a_sensor_end_to_end(self):
        sensors = self.client.get('/api/sensors/').json()['sensors']
        self.assertEqual(len(sensors), 1)
        slot = sensors[0]['slot']
        # Controls need the claim.
        self.assertEqual(_json(self.client, f'/api/sensors/{slot}/start/', {'mode': 'live'}).status_code, 409)
        self.assertEqual(_json(self.client, f'/api/sensors/{slot}/claim/').status_code, 200)
        self.assertEqual(_json(self.client, f'/api/sensors/{slot}/start/', {'mode': 'live'}).status_code, 200)
        self.assertEqual(_json(self.client, f'/api/sensors/{slot}/trigger/', {'type': 'blast'}).status_code, 200)
        time.sleep(0.4)
        state = self.client.get(f'/api/sensors/{slot}/state/').json()
        self.assertEqual(state['mode'], 'live')
        self.assertTrue(state['sensor']['controlled_by_me'])
        self.assertTrue(state['samples']['t'])

    def test_parallel_test_streams(self):
        self.client.get('/api/sensors/')
        a = _json(self.client, '/api/sensors/add/').json()['slot']
        b = _json(self.client, '/api/sensors/add/').json()['slot']
        for slot in (a, b):
            self.assertEqual(_json(self.client, f'/api/sensors/{slot}/start/', {'mode': 'live'}).status_code, 200)
        time.sleep(0.4)
        listed = {s['slot']: s for s in self.client.get('/api/sensors/').json()['sensors']}
        self.assertEqual(listed[a]['mode'], 'live')
        self.assertEqual(listed[b]['mode'], 'live')
        self.assertNotEqual(listed[a]['device_id'], listed[b]['device_id'])
        self.assertEqual(_json(self.client, f'/api/sensors/{b}/remove/').status_code, 200)
        self.assertNotIn(b, {s['slot'] for s in self.client.get('/api/sensors/').json()['sensors']})

    def test_unknown_sensor(self):
        self.assertEqual(self.client.get('/api/sensors/nope/state/').status_code, 404)


class ClaimTests(TestCase):
    def setUp(self):
        from geosensor.hub import SensorHub
        self.hub = SensorHub()
        self.sensor = self.hub.add_virtual()
        self.alice = {'email': 'alice@x', 'name': 'Alice'}
        self.bob = {'email': 'bob@x', 'name': 'Bob'}

    def tearDown(self):
        self.sensor.twin.stop()

    def test_one_controller_at_a_time_and_claims_lapse(self):
        from geosensor import hub as hubmod
        from geosensor.hub import ClaimError
        self.hub.claim(self.sensor.slot, self.alice)
        with self.assertRaises(ClaimError):
            self.hub.claim(self.sensor.slot, self.bob)
        with self.assertRaises(ClaimError):
            self.hub.require_control(self.sensor.slot, self.bob)
        # Bob can still watch.
        self.assertEqual(self.sensor.summary('bob@x')['controller']['name'], 'Alice')
        # Alice goes quiet for longer than the TTL: the claim lapses and Bob can take over.
        self.sensor.heartbeat -= hubmod.CLAIM_TTL_S + 1
        self.hub.claim(self.sensor.slot, self.bob)
        self.assertEqual(self.sensor.owner['email'], 'bob@x')

    def test_release(self):
        self.hub.claim(self.sensor.slot, self.alice)
        self.hub.release(self.sensor.slot, self.alice)
        self.hub.claim(self.sensor.slot, self.bob)


class _Resp:
    def __init__(self, status, body, cookies=None):
        import requests
        self.status_code = status
        self.ok = status < 400
        self._body = body
        self.cookies = requests.cookies.RequestsCookieJar()
        for k, v in (cookies or {}).items():
            self.cookies.set(k, v)

    def json(self):
        return self._body

    def raise_for_status(self):
        if not self.ok:
            import requests
            raise requests.HTTPError(str(self.status_code))


GEOPHONE_SENSORS = [
    {'id': 3, 'device_id': 'snl097-560', 'name': 'SNL097.560km', 'location_id': 1, 'location_name': 'Kaikoura',
     'is_active': True, 'registered': True, 'has_key': True},
    {'id': None, 'device_id': 'someone-else', 'registered': False},
]


@override_settings(GEOPHONE_URL='https://geophone.test', GOOGLE_CLIENT_ID='cid', GEOSENSOR_DESTINATION='')
class GeoPhoneSignInTests(TestCase):
    def setUp(self):
        _reset_hub()
        self.client = Client()

    def tearDown(self):
        _reset_hub()

    def sign_in(self):
        user = {'email': 'Alice@Example.com', 'name': 'Alice A', 'avatar_url': None}
        reply = _Resp(200, {'status': 'success', 'user': user}, {'sessionid': 'gp-s'})
        with mock.patch('geosensor.auth.requests.post', return_value=reply) as post:
            resp = _json(self.client, '/api/auth/google/', {'credential': 'tok'})
        return resp, post

    def test_everything_needs_sign_in(self):
        cfg = self.client.get('/api/auth/config/').json()
        self.assertTrue(cfg['auth_required'])
        self.assertEqual(cfg['google_client_id'], 'cid')
        self.assertIsNone(cfg['user'])
        for url in ['/api/sensors/', '/api/twin/info/', '/api/twin/library/']:
            self.assertEqual(self.client.get(url).status_code, 401, url)

    def test_sign_in_goes_through_geophone(self):
        resp, post = self.sign_in()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['user']['email'], 'alice@example.com')
        self.assertEqual(post.call_args[0][0], 'https://geophone.test/api/auth/google/')
        self.assertEqual(post.call_args[1]['json'], {'credential': 'tok'})
        # The GeoPhone session stays on the server.
        self.assertNotIn('gp-s', resp.content.decode())
        self.assertEqual(self.client.get('/api/auth/config/').json()['user']['name'], 'Alice A')

    def test_non_geophone_users_are_turned_away(self):
        reply = _Resp(403, {'error': 'No access grant found', 'code': 'no_access'})
        with mock.patch('geosensor.auth.requests.post', return_value=reply):
            resp = _json(self.client, '/api/auth/google/', {'credential': 'tok'})
        self.assertEqual(resp.status_code, 403)
        self.assertIn('not a GeoPhone user', resp.json()['message'])
        self.assertEqual(self.client.get('/api/sensors/').status_code, 401)

    def test_sensor_list_comes_from_geophone_with_the_users_session(self):
        self.sign_in()
        with mock.patch('geosensor.auth.requests.get', return_value=_Resp(200, GEOPHONE_SENSORS)) as get:
            sensors = self.client.get('/api/sensors/').json()['sensors']
        self.assertEqual(get.call_args[0][0], 'https://geophone.test/api/admin/sensors/')
        self.assertEqual(get.call_args[1]['cookies'], {'sessionid': 'gp-s'})
        self.assertEqual([s['device_id'] for s in sensors], ['snl097-560'])
        slot = sensors[0]['slot']
        _json(self.client, f'/api/sensors/{slot}/claim/')
        state = self.client.get(f'/api/sensors/{slot}/state/').json()
        self.assertEqual(state['config']['device_id'], 'snl097-560')
        self.assertEqual(state['config']['destination'], 'https://geophone.test/api/live/ingest/')

    def test_sensors_not_listed_for_the_user_are_hidden(self):
        self.sign_in()
        with mock.patch('geosensor.auth.requests.get', return_value=_Resp(200, [])):
            self.client.get('/api/sensors/')
        self.assertEqual(self.client.get('/api/sensors/snl097-560/state/').status_code, 404)

    def test_csrf_is_enforced_on_controls(self):
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(_json(client, '/api/auth/google/', {'credential': 'tok'}).status_code, 403)


@override_settings(GEOPHONE_URL='', GEOSENSOR_REQUIRE_SIGN_IN=True)
class DeploymentWithoutGeoPhoneTests(TestCase):
    def test_a_deployment_never_runs_open(self):
        client = Client()
        self.assertTrue(client.get('/api/auth/config/').json()['auth_required'])
        self.assertEqual(client.get('/api/sensors/').status_code, 401)
        resp = _json(client, '/api/auth/google/', {'credential': 'tok'})
        self.assertEqual(resp.status_code, 503)


def _utc_ms(iso):
    import datetime as dt
    return dt.datetime.fromisoformat(iso).replace(tzinfo=dt.timezone.utc).timestamp() * 1000.0


GEOPHONE_LOCATIONS = [
    {'id': 1, 'name': 'SNL', 'time_zone': 'Pacific/Auckland'},
    {'id': 2, 'name': 'Elsewhere', 'time_zone': 'UTC'},
]
# The 15:27 blast of 6 Aug (logger clock, NZST = UTC+12) at SNL, and the same minute at another station.
GEOPHONE_BATCHES = [
    {'id': 57, 'location_id': 1, 'device_id': 'csv-import-loc1', 'sample_count': 11522,
     'batch_start_ms': _utc_ms('2026-08-06T03:27:00'), 'batch_end_ms': _utc_ms('2026-08-06T03:27:59.950')},
    {'id': 58, 'location_id': 2, 'device_id': 'other', 'sample_count': 100,
     'batch_start_ms': _utc_ms('2026-08-06T03:27:00'), 'batch_end_ms': _utc_ms('2026-08-06T03:27:59.950')},
]


def _geophone_get(url, **kwargs):
    if url.endswith('/api/locations/'):
        return _Resp(200, GEOPHONE_LOCATIONS)
    if url.endswith('/api/data-batches/index/'):
        return _Resp(200, {'batches': GEOPHONE_BATCHES, 'has_more': False})
    return _Resp(404, {'error': 'not found'})


@override_settings(GEOPHONE_URL='https://geophone.test', GOOGLE_CLIENT_ID='cid', GEOSENSOR_DESTINATION='')
class StoredRecordingTests(TestCase):
    """Replaying the recordings stored in GeoPhone's database."""

    def setUp(self):
        _reset_hub()
        self.data = tempfile.mkdtemp()
        self.uploads = tempfile.mkdtemp()
        self.ctx = override_settings(GEOSENSOR_DATA_DIR=self.data, GEOSENSOR_UPLOAD_DIR=self.uploads)
        self.ctx.enable()
        self.client = Client()
        user = {'email': 'alice@example.com', 'name': 'Alice'}
        reply = _Resp(200, {'status': 'success', 'user': user}, {'sessionid': 'gp-s'})
        with mock.patch('geosensor.auth.requests.post', return_value=reply):
            _json(self.client, '/api/auth/google/', {'credential': 'tok'})

    def tearDown(self):
        _reset_hub()
        self.ctx.disable()
        shutil.rmtree(self.data, ignore_errors=True)
        shutil.rmtree(self.uploads, ignore_errors=True)

    def test_listing_puts_batches_on_the_station_clock(self):
        with mock.patch('geosensor.auth.requests.get', side_effect=_geophone_get) as get:
            body = self.client.get('/api/twin/library/').json()
        self.assertEqual(get.call_args[1]['cookies'], {'sessionid': 'gp-s'})
        self.assertIsNone(body['geophone_error'])
        self.assertEqual(body['geophone_files'], 2)
        files = {f['id']: f for d in body['days'] for f in d['files']}
        snl = files['geophone:57']
        # Named like the logger's CSV (after its last sample, NZ time) and tagged from the field log.
        self.assertEqual(snl['name'], 'SNL 2026-08-06_15-27-59')
        self.assertEqual((snl['day'], snl['start']), ('2026-08-06', '2026-08-06T15:27:00'))
        self.assertIn('blast', snl['events'])
        self.assertEqual(snl['samples'], 11522)
        # The field log belongs to SNL only.
        self.assertEqual(files['geophone:58']['events'], [])
        self.assertEqual(files['geophone:58']['start'], '2026-08-06T03:27:00')
        self.assertNotIn('gp-s', json.dumps(body))

    def test_listing_survives_geophone_being_down(self):
        import requests
        with mock.patch('geosensor.auth.requests.get', side_effect=requests.ConnectionError):
            resp = self.client.get('/api/twin/library/')
        self.assertEqual(resp.status_code, 200)
        self.assertIn('Could not list GeoPhone recordings', resp.json()['geophone_error'])

    def test_load_returns_station_clock_millivolts(self):
        from geosensor import stored
        t0 = _utc_ms('2026-08-06T03:27:00')
        reply = _Resp(200, {'times': [t0 + 5, t0], 'counts': [20, -10], 'lsb': 0.0000625})
        entry = {'name': 'SNL x', 'batch_id': 57, 'zone': 'Pacific/Auckland',
                 'base_url': 'https://geophone.test', 'cookies': {'sessionid': 'gp-s'}}
        with mock.patch('geosensor.stored.requests.get', return_value=reply) as get:
            t, mv, has_clock = stored.load(entry, 1.0)
        self.assertEqual(get.call_args[0][0], 'https://geophone.test/api/data-batches/57/samples/')
        self.assertEqual(get.call_args[1]['cookies'], {'sessionid': 'gp-s'})
        self.assertTrue(has_clock)
        local = _utc_ms('2026-08-06T15:27:00')
        self.assertEqual(list(t), [local, local + 5])
        self.assertAlmostEqual(mv[0], -10 * 0.0625)
        with mock.patch('geosensor.stored.requests.get', return_value=_Resp(401, {})):
            with self.assertRaisesRegex(OSError, 'sign in again'):
                stored.load(entry, 1.0)

    def test_reader_fetches_stored_batches_ahead_without_blocking(self):
        import threading
        import numpy as np
        from geosensor import stored
        from geosensor.twin import ReplayReader
        gate = threading.Event()

        def fake_load(entry, lsb):
            gate.wait(5)
            base = entry['batch_id'] * 1000.0
            return np.array([base, base + 5.0]), np.array([1.0, 2.0]), True

        files = [{'id': f'geophone:{i}', 'name': str(i), 'source': stored.SOURCE, 'batch_id': i} for i in (1, 2)]
        with mock.patch('geosensor.stored.load', side_effect=fake_load) as load:
            reader = ReplayReader(files, 1.0, 5.0, 500.0)
            t, _v = reader.read_until(10_000.0)
            self.assertEqual(t.size, 0)  # first batch still on its way: nothing yet, and no waiting
            gate.set()
            got = []
            deadline = time.time() + 5
            while time.time() < deadline and len(got) < 4:
                t, _v = reader.read_until(10_000.0)
                got.extend(t.tolist())
                time.sleep(0.01)
        self.assertEqual(len(got), 4)  # both batches, back to back
        self.assertEqual(load.call_count, 2)  # each fetched once, the second one ahead of time

    def test_replay_only_takes_batches_the_user_may_see(self):
        from geosensor import stored
        slot = _json(self.client, '/api/sensors/add/', {'name': 'Replay'}).json()['slot']
        with mock.patch('geosensor.auth.requests.get', side_effect=_geophone_get), \
                mock.patch.object(stored, 'load', side_effect=OSError('offline in tests')):
            resp = _json(self.client, f'/api/sensors/{slot}/start/',
                         {'mode': 'replay', 'files': ['geophone:57', 'geophone:999']})
            self.assertEqual(resp.status_code, 200)
            state = self.client.get(f'/api/sensors/{slot}/state/').json()
            _json(self.client, f'/api/sensors/{slot}/stop/')
        self.assertEqual([f['id'] for f in state['replay']['files']], ['geophone:57'])
        self.assertNotIn('gp-s', json.dumps(state))


@override_settings(GEOPHONE_URL='https://geophone.test', GOOGLE_CLIENT_ID='cid', GEOSENSOR_DESTINATION='',
                   LIVE_INGEST_API_KEY=None)
class SensorKeyActivationTests(TestCase):
    """A GeoPhone sensor runs only with its own key, and GeoPhone has to agree it's that sensor's key."""

    def setUp(self):
        _reset_hub()
        self.client = Client()
        GeoPhoneSignInTests.sign_in(self)
        with mock.patch('geosensor.auth.requests.get', return_value=_Resp(200, {'sensors': GEOPHONE_SENSORS})):
            self.slot = self.client.get('/api/sensors/').json()['sensors'][0]['slot']
        _json(self.client, f'/api/sensors/{self.slot}/claim/')

    def tearDown(self):
        _reset_hub()

    def twin(self):
        from geosensor.hub import get_hub
        return get_hub().get(self.slot).twin

    def test_needs_the_key_to_start(self):
        listed = self.client.get(f'/api/sensors/{self.slot}/state/').json()
        self.assertTrue(listed['key_required'])
        self.assertFalse(listed['activated'])
        self.assertTrue(listed['sensor']['needs_key'])
        resp = _json(self.client, f'/api/sensors/{self.slot}/start/', {'mode': 'live'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('key', resp.json()['message'])
        _json(self.client, f'/api/sensors/{self.slot}/config/', {'sensor_key': 'gph_right_key_for_snl'})
        self.assertEqual(_json(self.client, f'/api/sensors/{self.slot}/start/', {'mode': 'live'}).status_code, 200)
        self.assertTrue(self.client.get(f'/api/sensors/{self.slot}/state/').json()['activated'])

    def _run_with_reply(self, reply):
        twin = self.twin()
        twin._session.post = mock.Mock(return_value=reply)
        _json(self.client, f'/api/sensors/{self.slot}/config/', {'sensor_key': 'gph_some_key_123456'})
        _json(self.client, f'/api/sensors/{self.slot}/start/', {'mode': 'live'})
        end = time.monotonic() + 5
        while time.monotonic() < end and twin._session.post.call_count == 0:
            time.sleep(0.05)
        time.sleep(0.2)
        return twin

    def test_data_is_sent_with_the_sensor_key(self):
        ok = _Resp(200, {'status': 'success', 'batch_id': 1, 'events': [],
                         'sensor': {'device_id': 'snl097-560', 'registered': True}})
        twin = self._run_with_reply(ok)
        url, = twin._session.post.call_args[0]
        self.assertEqual(url, 'https://geophone.test/api/live/ingest/')
        self.assertEqual(twin._session.post.call_args[1]['headers']['X-Device-Key'], 'gph_some_key_123456')
        self.assertTrue(twin._session.post.call_args[1]['json']['samples'])
        self.assertEqual(twin.mode, 'live')

    def test_a_key_for_another_sensor_deactivates(self):
        other = _Resp(200, {'status': 'success', 'batch_id': 1, 'events': [],
                            'sensor': {'device_id': 'some-other-sensor', 'registered': True}})
        twin = self._run_with_reply(other)
        state = self.client.get(f'/api/sensors/{self.slot}/state/').json()
        self.assertEqual(state['mode'], 'idle')
        self.assertFalse(state['activated'])
        self.assertIn('some-other-sensor', state['link']['last_error'])

    def test_an_unknown_key_deactivates(self):
        twin = self._run_with_reply(_Resp(401, {'error': 'Invalid or missing device key'}))
        self.assertEqual(twin.mode, 'idle')
        self.assertIsNone(twin.public_config()['sensor_key_hint'])


ADMIN_SENSORS = [
    {'id': 3, 'device_id': 'snl097-560', 'name': 'SNL097.560km', 'number': 3, 'location_id': 1,
     'location_name': 'Kaikoura', 'model': 'GS-11D', 'serial_number': 'A1', 'is_active': True,
     'registered': True, 'has_key': True, 'key_hint': 'gph_ri…_snl'},
    {'id': 4, 'device_id': 'imported-7', 'name': 'Imported 7', 'location_id': 2, 'location_name': 'Ohau',
     'is_active': True, 'registered': False, 'has_key': False, 'key_hint': None},
    {'id': 5, 'device_id': 'spare-9', 'name': 'Spare 9', 'location_id': None, 'is_active': True,
     'registered': True, 'has_key': True, 'key_hint': 'gph_sp…re_9'},
]


def _register_get(admin=True):
    def get(url, **kwargs):
        if url.endswith('/api/admin/sensors/'):
            return _Resp(200, {'sensors': ADMIN_SENSORS}) if admin else _Resp(403, {'error': 'Admin access required'})
        return _Resp(200, {'sensors': GEOPHONE_SENSORS})
    return get


@override_settings(GEOPHONE_URL='https://geophone.test', GOOGLE_CLIENT_ID='cid', GEOSENSOR_DESTINATION='',
                   LIVE_INGEST_API_KEY=None)
class GeoPhoneSensorRegisterTests(TestCase):
    """The sensor list shows GeoPhone's whole register to admins, and keys fill in the sensor's details."""

    def setUp(self):
        _reset_hub()
        self.client = Client()
        GeoPhoneSignInTests.sign_in(self)

    def tearDown(self):
        _reset_hub()

    def listed(self, admin=True):
        with mock.patch('geosensor.auth.requests.get', side_effect=_register_get(admin)):
            body = self.client.get('/api/sensors/').json()
        return body['sensors']

    def test_admins_see_every_sensor_including_ones_without_a_key(self):
        sensors = self.listed()
        self.assertEqual([s['device_id'] for s in sensors], ['snl097-560', 'spare-9', 'imported-7'])
        self.assertFalse(sensors[2]['has_key'])
        self.assertNotIn('gph_', json.dumps(sensors))  # key hints stay on the server

    def test_others_fall_back_to_the_live_list(self):
        self.assertEqual([s['device_id'] for s in self.listed(admin=False)], ['snl097-560'])

    def test_a_key_fills_in_and_locks_the_details(self):
        slot = self.listed()[0]['slot']
        _json(self.client, f'/api/sensors/{slot}/claim/')
        cfg = _json(self.client, f'/api/sensors/{slot}/config/', {'sensor_key': 'gph_right_key_snl'}).json()['config']
        self.assertEqual(cfg['identity']['name'], 'SNL097.560km')
        self.assertEqual(cfg['identity']['location_name'], 'Kaikoura')
        self.assertEqual(cfg['identity']['serial_number'], 'A1')
        self.assertEqual(cfg['device_id'], 'snl097-560')
        # Locked while the key is set ...
        cfg = _json(self.client, f'/api/sensors/{slot}/config/', {'device_id': 'other', 'location_id': 9}).json()['config']
        self.assertEqual((cfg['device_id'], cfg['location_id']), ('snl097-560', 1))
        # ... and editable again once it's cleared.
        _json(self.client, f'/api/sensors/{slot}/config/', {'sensor_key': ''})
        cfg = _json(self.client, f'/api/sensors/{slot}/config/', {'device_id': 'other'}).json()['config']
        self.assertEqual(cfg['device_id'], 'other')
        self.assertIsNone(cfg['identity'])

    def test_another_sensors_key_is_refused(self):
        slot = self.listed()[0]['slot']
        _json(self.client, f'/api/sensors/{slot}/claim/')
        resp = _json(self.client, f'/api/sensors/{slot}/config/', {'sensor_key': 'gph_spare_key_re_9'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("isn't this sensor's key", resp.json()['message'])

    def test_a_sensor_without_a_key_cant_be_activated(self):
        slot = [s for s in self.listed() if s['device_id'] == 'imported-7'][0]['slot']
        _json(self.client, f'/api/sensors/{slot}/claim/')
        resp = _json(self.client, f'/api/sensors/{slot}/config/', {'sensor_key': 'gph_whatever_12345'})
        self.assertEqual(resp.status_code, 400)
        self.assertIn('no key in GeoPhone', resp.json()['message'])

    def test_a_test_stream_takes_the_details_of_the_sensor_its_key_belongs_to(self):
        self.listed()
        slot = _json(self.client, '/api/sensors/add/').json()['slot']
        cfg = _json(self.client, f'/api/sensors/{slot}/config/', {'sensor_key': 'gph_spare_key_re_9'}).json()['config']
        self.assertEqual(cfg['identity']['device_id'], 'spare-9')
        self.assertEqual(cfg['device_id'], 'spare-9')

    def test_signing_out_releases_control(self):
        slot = self.listed()[0]['slot']
        _json(self.client, f'/api/sensors/{slot}/claim/')
        with mock.patch('geosensor.auth.requests.post', return_value=_Resp(200, {})):
            _json(self.client, '/api/auth/logout/')
        from geosensor.hub import get_hub
        self.assertIsNone(get_hub().get(slot).owner)


class IdleStopTests(TestCase):
    def setUp(self):
        from geosensor.hub import SensorHub
        self.hub = SensorHub()
        self.sensor = self.hub.add_virtual()
        self.alice = {'email': 'alice@x', 'name': 'Alice'}

    def tearDown(self):
        self.sensor.twin.stop()

    def test_stops_after_the_set_minutes_with_nobody_in_control(self):
        from geosensor import hub as hubmod
        self.hub.claim(self.sensor.slot, self.alice)
        self.sensor.twin.update_config({'idle_stop_minutes': 2})
        self.sensor.twin.start_live()
        now = time.monotonic()
        self.assertEqual(self.hub.stop_unattended(now), [])  # Alice is in control
        self.assertIsNone(self.sensor.summary()['auto_stop_in_s'])
        # Alice closes the tab: her claim lapses after the TTL, then the 2 minutes run.
        lapse = self.sensor.heartbeat + hubmod.CLAIM_TTL_S
        self.assertEqual(self.hub.stop_unattended(lapse + 60), [])
        self.assertAlmostEqual(self.sensor.auto_stop_in(lapse + 60), 60, delta=1)
        self.assertEqual(self.hub.stop_unattended(lapse + 121), [self.sensor.slot])
        self.assertEqual(self.sensor.twin.mode, 'idle')

    def test_release_starts_the_countdown_and_zero_means_never(self):
        self.hub.claim(self.sensor.slot, self.alice)
        self.sensor.twin.start_live()
        self.assertEqual(self.sensor.twin.config['idle_stop_minutes'], 5)
        self.hub.release(self.sensor.slot, self.alice)
        released = time.monotonic()
        self.assertEqual(self.hub.stop_unattended(released + 299), [])
        self.sensor.twin.update_config({'idle_stop_minutes': 0})
        self.assertEqual(self.hub.stop_unattended(released + 3600), [])
        self.assertEqual(self.sensor.twin.mode, 'live')
