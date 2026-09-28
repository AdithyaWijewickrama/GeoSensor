import json
from django.test import TestCase, Client
from django.urls import reverse


class IngestEndpointTests(TestCase):
    """Integration tests for the GeoSensor data ingestion API endpoints."""

    def setUp(self):
        """Initializes the test client before each test case."""
        self.client = Client()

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
                {'t': 1000, 'v': 0.5},
                {'t': 1005, 'v': 85.2},
            ]
        }
        resp = self.client.post(
            '/api/live/ingest/',
            data=json.dumps(payload),
            content_type='application/json'
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data.get('status'), 'success')
        self.assertEqual(data.get('device_id'), 'test-device-1')
        self.assertEqual(data.get('received_samples'), 2)
        self.assertTrue(len(data.get('events', [])) > 0)

    def test_v1_ingest_post(self):
        """Verifies that the v1 ingest endpoint correctly processes single-value sensor readings."""
        payload = {
            'device_id': 'web-dummy-generator',
            'value': 25.4,
            'type': 'sensor_reading',
            'samples': [{'t': 2000, 'v': 25.4}]
        }
        resp = self.client.post(
            '/api/v1/ingest',
            data=json.dumps(payload),
            content_type='application/json'
        )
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
