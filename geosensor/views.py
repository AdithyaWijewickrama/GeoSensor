import hmac
import json
import os
import time
import mimetypes
from django.http import JsonResponse, HttpResponse, Http404
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings

from geosensor.detection import DEFAULT_THRESHOLD_MV, detect_events

_batch_counter = 0


def _device_key_ok(request):
    """True when no key is configured, or the X-Device-Key header matches it."""
    expected = settings.LIVE_INGEST_API_KEY
    if not expected:
        return True
    given = request.headers.get('X-Device-Key') or ''
    return hmac.compare_digest(given.encode(), expected.encode())


@csrf_exempt
def ingest_view(request):
    """Handles data ingestion from sender.py, the sensor twin, or other devices.

    When LIVE_INGEST_API_KEY is set, POSTs must carry it in the X-Device-Key
    header (the same rule as GeoPhone's ingest), otherwise they get a 401.
    """
    global _batch_counter
    if request.method == 'OPTIONS':
        return HttpResponse(status=200)

    if request.method != 'POST':
        return JsonResponse({'status': 'ok', 'message': 'GeoSensor ingestion endpoint ready'})

    if not _device_key_ok(request):
        return JsonResponse({'status': 'error', 'message': 'missing or invalid X-Device-Key'}, status=401)

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}

    _batch_counter += 1
    batch_id = _batch_counter

    device_id = data.get('device_id', 'unknown')
    samples = data.get('samples') or []  # each {'t': ms, 'v': millivolts}
    value = data.get('value')
    try:
        threshold = float(data.get('threshold', DEFAULT_THRESHOLD_MV))  # mV
    except (TypeError, ValueError):
        threshold = DEFAULT_THRESHOLD_MV

    pairs = []
    for s in samples:
        if not isinstance(s, dict):
            continue
        try:
            pairs.append((float(s.get('t', time.time() * 1000.0)), float(s.get('v', 0.0))))
        except (TypeError, ValueError):
            continue
    if not pairs and value is not None:
        try:
            pairs = [(time.time() * 1000.0, float(value))]
        except (TypeError, ValueError):
            pairs = []
    pairs.sort(key=lambda p: p[0])

    return JsonResponse({
        'status': 'success',
        'batch_id': batch_id,
        'device_id': device_id,
        'received_samples': len(pairs),
        'events': detect_events(pairs, threshold),
    })


def frontend_view(request):
    """Serves the frontend SPA index.html if built, otherwise an informational page."""
    dist_index = os.path.join(settings.BASE_DIR, 'frontend', 'dist', 'index.html')
    if os.path.exists(dist_index):
        with open(dist_index, 'r', encoding='utf-8') as f:
            return HttpResponse(f.read(), content_type='text/html')
    return JsonResponse({
        'name': 'GeoSensor Data Stream Controller Backend',
        'status': 'running',
        'api_endpoint': '/api/live/ingest/',
    })


def serve_dist_file(request, path):
    """Serves built static files and assets from frontend/dist directory with correct content type."""
    dist_dir = os.path.join(settings.BASE_DIR, 'frontend', 'dist')
    file_path = os.path.normpath(os.path.join(dist_dir, path))

    # Security check: ensure file path remains inside frontend/dist
    if not file_path.startswith(dist_dir) or not os.path.isfile(file_path):
        raise Http404("File not found")

    content_type, encoding = mimetypes.guess_type(file_path)
    if not content_type:
        if file_path.endswith('.svg'):
            content_type = 'image/svg+xml'
        elif file_path.endswith('.js') or file_path.endswith('.mjs'):
            content_type = 'application/javascript'
        elif file_path.endswith('.css'):
            content_type = 'text/css'
        else:
            content_type = 'application/octet-stream'

    with open(file_path, 'rb') as f:
        response = HttpResponse(f.read(), content_type=content_type)
        if encoding:
            response['Content-Encoding'] = encoding
        return response