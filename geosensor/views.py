import json
import os
import time
import mimetypes
from django.http import JsonResponse, HttpResponse, Http404
from django.views.decorators.csrf import csrf_exempt
from django.conf import settings
from dotenv import load_dotenv

load_dotenv()

_batch_counter = 0
_recent_samples = []

LIVE_INGEST_API_KEY=os.environ.get('LIVE_INGEST_API_KEY')

@csrf_exempt
def ingest_view(request):
    """Handles data ingestion from sender.py, web frontend, or simulated devices."""
    global _batch_counter, _recent_samples
    if request.method == 'OPTIONS':
        return HttpResponse(status=200)

    if request.method != 'POST':
        return JsonResponse({'status': 'ok', 'message': 'GeoSensor ingestion endpoint ready'})

    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
    except Exception:
        data = {}

    _batch_counter += 1
    batch_id = _batch_counter

    device_id = data.get('device_id', 'unknown')

    location_id = data.get('location_id')
    samples = data.get('samples', [])  # each {'t': ms, 'v': millivolts}
    value = data.get('value')
    threshold = data.get('threshold', 50.0)  # millivolts; real recorded impacts peak ~50-120mV

    events = []
    # If samples or value passed, perform simple peak detection
    if samples:
        for s in samples:
            v = s.get('v', 0.0)
            t = s.get('t', time.time() * 1000.0)
            if abs(v) > threshold:
                events.append({
                    'start_time': t,
                    'end_time': t + 1000,
                    'peak_score': round(abs(v), 2),
                    'predicted_label': 'High Vibration Anomaly',
                    'predicted_confidence': 0.88,
                })
    elif value is not None:
        if abs(value) > threshold:
            events.append({
                'start_time': time.time() * 1000,
                'end_time': time.time() * 1000 + 1000,
                'peak_score': round(abs(value), 2),
                'predicted_label': 'High Vibration Anomaly',
                'predicted_confidence': 0.85,
            })

    return JsonResponse({
        'status': 'success',
        'batch_id': batch_id,
        'device_id': device_id,
        'received_samples': len(samples) if samples else 1,
        'events': events,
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