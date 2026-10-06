"""Sign-in through GeoPhone: only people GeoPhone grants access to can use this app.

The browser gets a Google ID token (Google Identity Services, with the same
client ID GeoPhone uses) and posts it here. This server hands it to GeoPhone's
/api/auth/google/, which verifies it and checks the account's access grant.
On success GeoPhone returns a session; we keep its cookies in this server's
session (never in the browser) and use them for GeoPhone calls made on that
person's behalf, such as listing the sensors they may see.

Without GEOPHONE_URL the app runs in local mode: no sign-in, one local user.
"""
import functools
import time

import requests
from django.conf import settings
from django.http import JsonResponse

LOCAL_USER = {'email': 'local', 'name': 'Local user'}
RECHECK_S = 300  # how often a session is re-confirmed with GeoPhone


def geophone_url():
    return (getattr(settings, 'GEOPHONE_URL', '') or '').rstrip('/')


def auth_required():
    """Sign-in is on when GeoPhone is configured, and always on a deployment (GEOSENSOR_REQUIRE_SIGN_IN),
    so a public server never runs open just because GEOPHONE_URL was forgotten."""
    return bool(geophone_url()) or bool(getattr(settings, 'GEOSENSOR_REQUIRE_SIGN_IN', False))


def current_user(request):
    if not auth_required():
        return LOCAL_USER
    return request.session.get('user')


def geophone_get(request, path, **kwargs):
    """GET a GeoPhone API path as the signed-in user."""
    cookies = request.session.get('geophone_cookies') or {}
    return requests.get(geophone_url() + path, cookies=cookies, timeout=kwargs.pop('timeout', 15), **kwargs)


def _still_valid(request):
    """Re-confirms the GeoPhone session now and then, so revoked access stops working here too."""
    checked = request.session.get('checked_at', 0)
    if time.time() - checked < RECHECK_S:
        return True
    try:
        resp = geophone_get(request, '/api/auth/me/', timeout=10)
        ok = resp.ok and (resp.json() or {}).get('authenticated')
    except (requests.RequestException, ValueError):
        return True  # GeoPhone unreachable: don't lock people out mid-session
    if ok:
        request.session['checked_at'] = time.time()
    return bool(ok)


def require_user(view):
    """Rejects requests without a signed-in GeoPhone user; passes the user as request.geo_user."""
    @functools.wraps(view)
    def wrapped(request, *args, **kwargs):
        user = current_user(request)
        if user and auth_required() and not _still_valid(request):
            request.session.flush()
            user = None
        if not user:
            return JsonResponse({'status': 'error', 'message': 'sign in first', 'code': 'auth'}, status=401)
        request.geo_user = user
        return view(request, *args, **kwargs)
    return wrapped


def sign_in(request, credential):
    """Checks a Google ID token with GeoPhone. Returns (user, None) or (None, (status, message))."""
    if not geophone_url():
        return None, (503, 'Sign-in is not set up: GEOPHONE_URL is missing on the server')
    try:
        resp = requests.post(geophone_url() + '/api/auth/google/', json={'credential': credential}, timeout=20)
    except requests.RequestException as exc:
        return None, (502, f'GeoPhone could not be reached ({type(exc).__name__})')
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if not resp.ok:
        message = body.get('error') or f'GeoPhone answered HTTP {resp.status_code}'
        if body.get('code') == 'no_access':
            message = 'This Google account is not a GeoPhone user. Ask a GeoPhone admin for access.'
        return None, (resp.status_code if resp.status_code in (400, 401, 403) else 502, message)
    info = body.get('user') or {}
    email = (info.get('email') or '').lower()
    if not email:
        return None, (502, 'GeoPhone did not say who signed in')
    name = info.get('name') or ' '.join(x for x in (info.get('first_name'), info.get('last_name')) if x) or email
    user = {'email': email, 'name': name, 'picture': info.get('avatar_url')}
    request.session.cycle_key()
    request.session['user'] = user
    request.session['geophone_cookies'] = resp.cookies.get_dict()
    request.session['checked_at'] = time.time()
    return user, None


def sign_out(request):
    cookies = request.session.get('geophone_cookies') or {}
    if cookies and auth_required():
        try:
            requests.post(geophone_url() + '/api/auth/logout/', cookies=cookies, timeout=5)
        except requests.RequestException:
            pass
    request.session.flush()
