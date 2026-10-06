"""JSON API the dashboard uses to drive the sensor twin."""
import json

from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from geosensor import library
from geosensor.twin import REPLAY_SPEEDS, get_twin, test_destination


def _body(request):
    try:
        data = json.loads(request.body.decode('utf-8')) if request.body else {}
    except (ValueError, UnicodeDecodeError):
        data = {}
    return data if isinstance(data, dict) else {}


def _int_arg(request, name):
    try:
        return int(request.GET[name])
    except (KeyError, ValueError):
        return None


def _bad(message):
    return JsonResponse({'status': 'error', 'message': message}, status=400)


@require_GET
def info_view(request):
    """Static facts about the virtual sensor: the ADC, its timing and the events it can produce."""
    twin = get_twin()
    return JsonResponse({'device': twin.device(), 'event_types': twin.event_catalog(),
                         'replay_speeds': list(REPLAY_SPEEDS)})


@require_GET
def state_view(request):
    """Everything new since the client's last poll: samples, events, log lines, counters."""
    return JsonResponse(get_twin().state(since_seq=_int_arg(request, 'since'),
                                         since_event=_int_arg(request, 'events') or 0,
                                         since_log=_int_arg(request, 'logs') or 0))


@csrf_exempt
@require_POST
def config_view(request):
    try:
        cfg = get_twin().update_config(_body(request))
    except (TypeError, ValueError) as exc:
        return _bad(str(exc))
    return JsonResponse({'status': 'ok', 'config': cfg})


@csrf_exempt
@require_POST
def start_view(request):
    data = _body(request)
    twin = get_twin()
    try:
        if data.get('config'):
            twin.update_config(data['config'])
        if data.get('mode') == 'replay':
            twin.start_replay(data.get('files') or [])
        elif data.get('mode') == 'live':
            twin.start_live()
        else:
            return _bad("mode must be 'live' or 'replay'")
    except (TypeError, ValueError) as exc:
        return _bad(str(exc))
    return JsonResponse({'status': 'ok', 'mode': twin.mode})


@csrf_exempt
@require_POST
def stop_view(request):
    get_twin().stop()
    return JsonResponse({'status': 'ok'})


@csrf_exempt
@require_POST
def pause_view(request):
    get_twin().set_paused(bool(_body(request).get('paused', True)))
    return JsonResponse({'status': 'ok'})


@csrf_exempt
@require_POST
def seek_view(request):
    try:
        get_twin().seek(int(_body(request).get('index', 0)))
    except (TypeError, ValueError) as exc:
        return _bad(str(exc))
    return JsonResponse({'status': 'ok'})


@csrf_exempt
@require_POST
def trigger_view(request):
    data = _body(request)
    try:
        get_twin().trigger(data.get('type', 'random'), gain=data.get('gain'), duration_s=data.get('duration_s'))
    except (TypeError, ValueError) as exc:
        return _bad(str(exc))
    return JsonResponse({'status': 'ok'})


@csrf_exempt
@require_POST
def test_link_view(request):
    url = str(_body(request).get('destination') or '').strip()
    if not url.startswith(('http://', 'https://')):
        return _bad('destination must be an http:// or https:// URL')
    return JsonResponse(test_destination(url))


@require_GET
def library_view(request):
    return JsonResponse(library.listing())


@csrf_exempt
@require_POST
def upload_view(request):
    saved, errors = [], []
    for f in request.FILES.getlist('files'):
        try:
            saved.append(library.save_upload(f))
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    return JsonResponse({'status': 'ok' if saved else 'error', 'saved': saved, 'errors': errors},
                        status=200 if saved else 400)


@csrf_exempt
@require_POST
def delete_upload_view(request):
    try:
        library.delete_upload(_body(request).get('id'))
    except (OSError, ValueError) as exc:
        return _bad(str(exc))
    return JsonResponse({'status': 'ok'})
