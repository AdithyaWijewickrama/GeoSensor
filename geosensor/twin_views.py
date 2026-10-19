"""JSON API the dashboard uses: sign-in, the sensor list, and driving one sensor.

Watching a sensor needs a signed-in user; changing anything about it needs
that user to hold the sensor's claim (see hub.py). POSTs are CSRF-protected:
the dashboard sends the csrftoken cookie back as X-CSRFToken.
"""
import json

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from geosensor import auth, library, stored
from geosensor.auth import require_user
from geosensor.hub import ClaimError, get_hub, slugify
from geosensor.twin import IDENTITY_FIELDS, REPLAY_SPEEDS, hint_for, model_info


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


def _bad(message, status=400):
    return JsonResponse({'status': 'error', 'message': message}, status=status)


# ---- sign-in --------------------------------------------------------------------------------

@require_GET
@ensure_csrf_cookie
def auth_config_view(request):
    """What the login screen needs, and who is signed in (if anyone)."""
    return JsonResponse({
        'auth_required': auth.auth_required(),
        'google_client_id': getattr(settings, 'GOOGLE_CLIENT_ID', '') or '',
        'geophone_url': auth.geophone_url(),
        'user': auth.current_user(request),
    })


@require_POST
def auth_google_view(request):
    if not auth.auth_required():
        return JsonResponse({'status': 'ok', 'user': auth.LOCAL_USER})
    credential = _body(request).get('credential')
    if not credential:
        return _bad('Google credential required')
    user, error = auth.sign_in(request, credential)
    if error:
        return _bad(error[1], status=error[0])
    return JsonResponse({'status': 'ok', 'user': user})


@require_POST
def auth_logout_view(request):
    # Signing out hands back every sensor the person controlled; their idle-stop timers start now.
    user = auth.current_user(request)
    if user:
        get_hub().release_all(user)
    auth.sign_out(request)
    return JsonResponse({'status': 'ok'})


# ---- sensors --------------------------------------------------------------------------------

@require_GET
@require_user
def info_view(request):
    """Static facts about the virtual sensor: the ADC, its timing and the events it can produce."""
    device, event_types = model_info()
    return JsonResponse({'device': device, 'event_types': event_types, 'replay_speeds': list(REPLAY_SPEEDS)})


def _geophone_sensors(request):
    """Every GeoPhone sensor the signed-in user may see, as hub metadata, plus their key hints.

    Admins get GeoPhone's full sensor register (/api/admin/sensors/); everyone else gets
    the sensors GeoPhone shows them live (/api/live/sensors/: sensors that have a key, or
    are streaming). Rows without an ingest id are anonymous streams and are skipped.
    Key hints stay on the server: they let a pasted key be matched to its sensor.
    Raises on failure.
    """
    resp = auth.geophone_get(request, '/api/admin/sensors/')
    if resp.status_code in (401, 403, 404):
        resp = auth.geophone_get(request, '/api/live/sensors/')
    resp.raise_for_status()
    rows = resp.json()
    rows = rows.get('sensors', rows) if isinstance(rows, dict) else rows
    out, hints = [], {}
    for r in rows or []:
        if not r.get('device_id') or r.get('id') is None:
            continue
        placement = r.get('placement') or {}
        out.append({
            'slot': slugify(r['device_id']),
            'name': r.get('name') or r['device_id'],
            'device_id': r['device_id'],
            'number': r.get('number'),
            'location_id': r.get('location_id'),
            'location_name': r.get('location_name'),
            'model': r.get('model') or '',
            'serial_number': r.get('serial_number') or '',
            'placed_at': placement.get('placed_at'),
            'registered': True,
            'virtual': False,
            'geophone_id': r.get('id'),
            'has_key': bool(r.get('has_key')),
            'is_active': r.get('is_active') is not False,
        })
        if r.get('key_hint'):
            hints[r['device_id']] = r['key_hint']
    out.sort(key=lambda m: (not m['has_key'], not m['is_active'], str(m['name']).lower()))
    return out, hints


@require_GET
@require_user
def sensors_view(request):
    hub = get_hub()
    error = None
    listed = []
    if auth.auth_required():
        try:
            listed, hints = _geophone_sensors(request)
            request.session['key_hints'] = hints
        except (requests.RequestException, ValueError) as exc:
            error = f'Could not load sensors from GeoPhone ({type(exc).__name__})'
        request.session['visible_sensors'] = {m['slot']: m for m in listed}
    elif not hub.sensors:
        hub.add_virtual('Virtual sensor 1')
    email = request.geo_user['email']
    running = {s['slot']: s for s in hub.summaries(email)}
    out = []
    for meta in listed:
        if meta['slot'] in running:
            out.append({**meta, **running.pop(meta['slot'])})
        else:
            out.append({**meta, 'mode': 'idle', 'paused': False, 'controller': None,
                        'controlled_by_me': False, 'samples': 0, 'sent': 0})
    # Test streams, plus anything still running that GeoPhone no longer lists.
    out.extend(s for s in running.values() if s.get('virtual') or not auth.auth_required())
    return JsonResponse({'sensors': out, 'error': error, 'max_sensors': hub.max_sensors,
                         'running': len(hub.sensors)})


@require_POST
@require_user
def add_virtual_view(request):
    try:
        sensor = get_hub().add_virtual((_body(request).get('name') or '').strip() or None)
    except ValueError as exc:
        return _bad(str(exc))
    get_hub().claim(sensor.slot, request.geo_user)
    return JsonResponse({'status': 'ok', 'slot': sensor.slot})


def _sensor(request, slot):
    """The hub sensor for slot, created on first use if the user is allowed to see it."""
    hub = get_hub()
    visible = request.session.get('visible_sensors') or {}
    try:
        sensor = hub.get(slot)
    except KeyError:
        if slot not in visible:
            raise
        return hub.ensure(slot, visible[slot])
    # GeoPhone decides which registered sensors a user may see; test streams are open to all.
    if auth.auth_required() and not sensor.meta.get('virtual') and slot not in visible:
        raise KeyError(slot)
    return sensor


def sensor_view(require_control=False, method='GET'):
    """Decorates a per-sensor view: signed-in user, known sensor, and (optionally) the claim."""
    def deco(view):
        def wrapped(request, slot):
            if request.method != method:
                return _bad('method not allowed', status=405)
            try:
                sensor = _sensor(request, slot)
            except KeyError:
                return _bad('no such sensor', status=404)
            except ValueError as exc:
                return _bad(str(exc))
            hub = get_hub()
            if require_control:
                try:
                    hub.require_control(slot, request.geo_user)
                except ClaimError as exc:
                    return _bad(str(exc), status=409)
            else:
                hub.touch(slot, request.geo_user)
            try:
                return view(request, sensor)
            except ClaimError as exc:
                return _bad(str(exc), status=409)
            except (TypeError, ValueError) as exc:
                return _bad(str(exc))
        wrapped.__name__ = view.__name__
        return require_user(wrapped)
    return deco


@sensor_view()
def state_view(request, sensor):
    """Everything new since the client's last poll: samples, events, log lines, counters, and the claim."""
    state = sensor.twin.state(since_seq=_int_arg(request, 'since'),
                              since_event=_int_arg(request, 'events') or 0,
                              since_log=_int_arg(request, 'logs') or 0)
    state['sensor'] = sensor.summary(request.geo_user['email'])
    return JsonResponse(state)


@sensor_view(method='POST')
def claim_view(request, sensor):
    get_hub().claim(sensor.slot, request.geo_user)
    return JsonResponse({'status': 'ok', 'sensor': sensor.summary(request.geo_user['email'])})


@sensor_view(method='POST')
def release_view(request, sensor):
    get_hub().release(sensor.slot, request.geo_user)
    return JsonResponse({'status': 'ok'})


@sensor_view(require_control=True, method='POST')
def remove_view(request, sensor):
    get_hub().remove(sensor.slot, request.geo_user)
    return JsonResponse({'status': 'ok'})


@sensor_view(require_control=True, method='POST')
def config_view(request, sensor):
    changes = _body(request)
    key = str(changes.get('sensor_key') or '').strip() if 'sensor_key' in changes else None
    if key:
        changes['identity'] = _identity_for_key(request, sensor, key)
    return JsonResponse({'status': 'ok', 'config': sensor.twin.update_config(changes)})


def _identity_for_key(request, sensor, key):
    """Which GeoPhone sensor a pasted key belongs to, so the Uplink details can be filled in.

    A GeoPhone sensor's own slot takes its details from GeoPhone's register; the key must
    match that sensor's key hint when GeoPhone gave us one. A test stream looks the key up
    among the sensors the user can see (admins only, as only they get hints); otherwise
    its details are filled in from GeoPhone's answer to the first batch.
    Raises ValueError when the key can't be this sensor's.
    """
    hint = hint_for(key)
    hints = request.session.get('key_hints') or {}
    visible = request.session.get('visible_sensors') or {}
    if not sensor.meta.get('virtual'):
        if not sensor.meta.get('has_key', True):
            raise ValueError('This sensor has no key in GeoPhone yet. Create one in GeoPhone › Admin › Sensors first.')
        expected = hints.get(sensor.meta['device_id'])
        if expected and expected != hint:
            raise ValueError("That isn't this sensor's key (GeoPhone shows a different one).")
        return {k: sensor.meta.get(k) for k in IDENTITY_FIELDS}
    for meta in visible.values():
        if hints.get(meta['device_id']) == hint:
            return {k: meta.get(k) for k in IDENTITY_FIELDS}
    return None


@sensor_view(require_control=True, method='POST')
def start_view(request, sensor):
    data = _body(request)
    twin = sensor.twin
    if data.get('config'):
        twin.update_config(data['config'])
    if data.get('mode') == 'replay':
        file_ids = [str(f) for f in data.get('files') or []]
        try:
            stored_files = stored.resolve(request, file_ids)
        except (requests.RequestException, ValueError) as exc:
            return _bad(f'Could not look up GeoPhone recordings ({type(exc).__name__})', status=502)
        twin.start_replay(file_ids, stored_files)
    elif data.get('mode') == 'live':
        twin.start_live()
    else:
        return _bad("mode must be 'live' or 'replay'")
    return JsonResponse({'status': 'ok', 'mode': twin.mode})


@sensor_view(require_control=True, method='POST')
def stop_view(request, sensor):
    sensor.twin.stop()
    return JsonResponse({'status': 'ok'})


@sensor_view(require_control=True, method='POST')
def pause_view(request, sensor):
    sensor.twin.set_paused(bool(_body(request).get('paused', True)))
    return JsonResponse({'status': 'ok'})


@sensor_view(require_control=True, method='POST')
def seek_view(request, sensor):
    sensor.twin.seek(int(_body(request).get('index', 0)))
    return JsonResponse({'status': 'ok'})


@sensor_view(require_control=True, method='POST')
def trigger_view(request, sensor):
    data = _body(request)
    sensor.twin.trigger(data.get('type', 'random'), gain=data.get('gain'), duration_s=data.get('duration_s'))
    return JsonResponse({'status': 'ok'})


@sensor_view(require_control=True, method='POST')
def test_link_view(request, sensor):
    url = str(_body(request).get('destination') or '').strip()
    if not url.startswith(('http://', 'https://')):
        return _bad('destination must be an http:// or https:// URL')
    return JsonResponse(sensor.twin.test_link(url))


# ---- recordings -----------------------------------------------------------------------------

@require_GET
@require_user
def library_view(request):
    """The local recordings plus the batches stored in GeoPhone that this user may see."""
    listing = library.listing()
    listing['geophone_error'] = None
    try:
        extra = stored.files(request)
    except (requests.RequestException, ValueError) as exc:
        extra = []
        listing['geophone_error'] = f'Could not list GeoPhone recordings ({type(exc).__name__})'
    if extra:
        days = {d['day']: d['files'] for d in listing['days']}
        for f in extra:
            days.setdefault(f['day'], []).append({k: v for k, v in f.items() if k not in ('batch_id', 'zone')})
        listing['days'] = [{'day': d, 'files': sorted(days[d], key=lambda f: (f['start'] or '', f['name']))}
                           for d in sorted(days)]
        listing['total_files'] += len(extra)
    listing['geophone_files'] = len(extra)
    return JsonResponse(listing)


@require_POST
@require_user
def upload_view(request):
    saved, errors = [], []
    for f in request.FILES.getlist('files'):
        try:
            saved.append(library.save_upload(f))
        except (OSError, ValueError) as exc:
            errors.append(str(exc))
    return JsonResponse({'status': 'ok' if saved else 'error', 'saved': saved, 'errors': errors},
                        status=200 if saved else 400)


@require_POST
@require_user
def delete_upload_view(request):
    try:
        library.delete_upload(_body(request).get('id'))
    except (OSError, ValueError) as exc:
        return _bad(str(exc))
    return JsonResponse({'status': 'ok'})
