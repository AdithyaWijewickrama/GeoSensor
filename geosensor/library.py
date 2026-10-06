"""The CSV recordings the twin can replay: the field-data folder plus files uploaded from the dashboard.

Files are addressed by an id of the form '<source>:<file name>' (source is
'data' or 'upload'), never by a client-supplied path, so a request can only
reach files that a listing returned.
"""
import datetime as dt
import json
import os
import re

from django.conf import settings

CATALOG_PATH = os.path.join(settings.BASE_DIR, 'sender', 'event_catalog.json')
FILE_SECONDS = 60.0  # each logger file holds about a minute, named after its last sample
_NAME_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})-(\d{2})\.csv$')
_SAFE_NAME_RE = re.compile(r'[^A-Za-z0-9._-]+')


def data_dir():
    """The field-data folder, or None when it is not configured or not present."""
    path = getattr(settings, 'GEOSENSOR_DATA_DIR', None)
    return path if path and os.path.isdir(path) else None


def upload_dir():
    path = settings.GEOSENSOR_UPLOAD_DIR
    os.makedirs(path, exist_ok=True)
    return path


def _file_end(name):
    """Logger file name -> its last sample's time, or None if the name isn't logger-style."""
    m = _NAME_RE.match(name)
    if not m:
        return None
    return dt.datetime.fromisoformat(f'{m[1]}T{m[2]}:{m[3]}:{m[4]}')


_catalog_cache = None


def known_events():
    """[(start, end, class, label, note)] from the training catalog: the field-log events placed on the logger clock."""
    global _catalog_cache
    if _catalog_cache is None:
        rows = []
        try:
            with open(CATALOG_PATH, encoding='utf-8') as f:
                classes = json.load(f).get('classes', {})
        except (OSError, ValueError):
            classes = {}
        for name, cls in classes.items():
            for start, end, *note in cls.get('windows', []):
                rows.append((dt.datetime.fromisoformat(start), dt.datetime.fromisoformat(end),
                             name, cls.get('label', name), note[0] if note else ''))
        _catalog_cache = rows
    return _catalog_cache


def _events_in(start, end):
    """Event types the field log places inside [start, end)."""
    return sorted({c for s, e, c, _label, _note in known_events() if s < end and e > start})


def _describe(source, folder, name):
    path = os.path.join(folder, name)
    end = _file_end(name)
    item = {
        'id': f'{source}:{name}',
        'name': name,
        'source': source,
        'size': os.path.getsize(path),
        'day': end.date().isoformat() if end else None,
        'start': (end - dt.timedelta(seconds=FILE_SECONDS)).isoformat() if end else None,
        'end': end.isoformat() if end else None,
        'events': _events_in(end - dt.timedelta(seconds=FILE_SECONDS), end) if end else [],
    }
    return item


def _list(source, folder):
    if not folder:
        return []
    names = sorted(n for n in os.listdir(folder) if n.lower().endswith('.csv') and n != 'labels.csv')
    return [_describe(source, folder, n) for n in names]


def listing():
    """Everything replayable, grouped by day, plus the known field-log events."""
    files = _list('data', data_dir()) + _list('upload', upload_dir())
    days = {}
    for f in files:
        days.setdefault(f['day'] or 'Other files', []).append(f)
    return {
        'data_dir': data_dir(),
        'data_dir_setting': getattr(settings, 'GEOSENSOR_DATA_DIR', None),
        'days': [{'day': d, 'files': days[d]} for d in sorted(days)],
        'known_events': [{'type': c, 'label': label, 'note': note, 'start': s.isoformat(), 'end': e.isoformat()}
                         for s, e, c, label, note in known_events()],
        'total_files': len(files),
    }


def resolve(file_id):
    """File id -> absolute path. Raises ValueError for anything that isn't a listed CSV."""
    source, _, name = str(file_id).partition(':')
    folder = {'data': data_dir(), 'upload': upload_dir()}.get(source)
    if not folder or not name or os.path.basename(name) != name or not name.lower().endswith('.csv'):
        raise ValueError(f'unknown file {file_id!r}')
    path = os.path.join(folder, name)
    if not os.path.isfile(path):
        raise ValueError(f'unknown file {file_id!r}')
    return path


def save_upload(uploaded):
    """Stores an uploaded CSV under a safe name and returns its listing entry."""
    name = _SAFE_NAME_RE.sub('_', os.path.basename(uploaded.name)) or 'upload.csv'
    if not name.lower().endswith('.csv'):
        raise ValueError(f'{uploaded.name} is not a .csv file')
    folder = upload_dir()
    with open(os.path.join(folder, name), 'wb') as f:
        for chunk in uploaded.chunks():
            f.write(chunk)
    return _describe('upload', folder, name)


def delete_upload(file_id):
    source, _, _ = str(file_id).partition(':')
    if source != 'upload':
        raise ValueError('only uploaded files can be removed')
    os.remove(resolve(file_id))
