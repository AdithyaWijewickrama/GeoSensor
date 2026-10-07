"""Recordings stored in GeoPhone's database, replayed like the CSV files in library.py.

GeoPhone keeps every imported logger file as a DataBatch (about a minute of samples).
Its index lists the batches a signed-in user may see, and
/api/data-batches/<id>/samples/ hands out one batch at full resolution.

Batch times are UTC. Here they are put on the station's own clock, the clock the logger
names its files by, so a stored batch gets the same name as its CSV in the field-data
folder and lines up with the field-log events.
"""
import datetime as dt
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import numpy as np
import requests
from django.conf import settings

from geosensor import auth, library

SOURCE = 'geophone'
INDEX_PAGE = 20000
MAX_PAGES = 10


def _zone(name):
    try:
        return ZoneInfo(name or 'UTC')
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo('UTC')


def _wall(ms, zone):
    """UTC epoch ms -> naive datetime on the station clock."""
    return dt.datetime.fromtimestamp(ms / 1000.0, tz=dt.timezone.utc).astimezone(zone).replace(tzinfo=None)


def _get_json(request, path, **params):
    resp = auth.geophone_get(request, path, params=params, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _stations(request):
    """{location id: (name, zone)} for the stations the user may see."""
    rows = _get_json(request, '/api/locations/')
    rows = rows.get('locations', []) if isinstance(rows, dict) else rows
    return {r['id']: (r.get('name') or f"Station {r['id']}", _zone(r.get('time_zone'))) for r in rows or []}


def _batches(request):
    out, cursor = [], {}
    for _ in range(MAX_PAGES):
        page = _get_json(request, '/api/data-batches/index/', location_id='all', limit=INDEX_PAGE, **cursor)
        out.extend(page.get('batches') or [])
        if not page.get('has_more'):
            break
        cursor = {'after_start_ms': page['next_cursor'], 'after_id': page['next_cursor_id']}
    return out


def _describe(batch, stations):
    name, zone = stations.get(batch['location_id'], (None, ZoneInfo('UTC')))
    start, end = _wall(batch['batch_start_ms'], zone), _wall(batch['batch_end_ms'], zone)
    field_log = name and name.startswith(getattr(settings, 'GEOSENSOR_FIELD_LOG_STATION', 'SNL'))
    return {
        'id': f"{SOURCE}:{batch['id']}",
        # The logger names a file after its last sample: same name as the CSV it came from.
        'name': f"{name or 'GeoPhone'} {end.strftime('%Y-%m-%d_%H-%M-%S')}",
        'source': SOURCE,
        'station': name,
        'samples': batch.get('sample_count'),
        'size': None,
        'day': start.date().isoformat(),
        'start': start.isoformat(timespec='seconds'),
        'end': end.isoformat(timespec='seconds'),
        'events': library._events_in(start, end) if field_log else [],
        'batch_id': batch['id'],
        'zone': zone.key,
    }


def files(request):
    """Every stored batch the signed-in user may see, as library entries in time order."""
    if not auth.auth_required() or not auth.geophone_url():
        return []
    stations = _stations(request)
    return [_describe(b, stations) for b in _batches(request)]


def resolve(request, file_ids):
    """Replay entries for the requested stored-batch ids, carrying what the replay thread
    needs to fetch them later as this user. Ids the user can't see are left out."""
    wanted = {fid for fid in file_ids if str(fid).startswith(SOURCE + ':')}
    if not wanted:
        return {}
    cookies = dict(request.session.get('geophone_cookies') or {})
    return {f['id']: {**f, 'base_url': auth.geophone_url(), 'cookies': cookies}
            for f in files(request) if f['id'] in wanted}


def load(entry, lsb_volts):
    """One stored batch -> (station-clock ms, mV, has_clock), like twin.load_recording."""
    try:
        resp = requests.get(f"{entry['base_url']}/api/data-batches/{entry['batch_id']}/samples/",
                            cookies=entry['cookies'], timeout=15)
    except requests.RequestException as exc:
        raise OSError(f"{entry['name']}: GeoPhone could not be reached ({type(exc).__name__})") from exc
    if resp.status_code in (401, 403):
        raise OSError(f"{entry['name']}: GeoPhone refused the request; sign in again")
    if not resp.ok:
        raise OSError(f"{entry['name']}: GeoPhone answered HTTP {resp.status_code}")
    data = resp.json()
    times = np.asarray(data.get('times') or [], dtype=float)
    if 'counts' in data:
        mv = np.asarray(data['counts'], dtype=float) * float(data.get('lsb') or lsb_volts) * 1000.0
    else:
        mv = np.asarray(data.get('volts') or [], dtype=float) * 1000.0
    if not len(times) or len(times) != len(mv):
        raise ValueError(f"{entry['name']}: no samples")
    # Shift onto the station clock; a minute-long batch never straddles a clock change.
    first = dt.datetime.fromtimestamp(times[0] / 1000.0, tz=dt.timezone.utc)
    offset_ms = first.astimezone(_zone(entry.get('zone'))).utcoffset().total_seconds() * 1000.0
    order = np.argsort(times, kind='stable')
    return times[order] + offset_ms, mv[order], True
