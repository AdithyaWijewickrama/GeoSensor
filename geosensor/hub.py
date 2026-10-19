"""Every virtual sensor this server runs, and who is controlling each one.

A sensor is a SensorTwin plus a claim. Anyone signed in can watch any sensor;
only the person holding its claim can drive it. A claim lapses after
CLAIM_TTL_S without activity from its holder (closing the tab is enough), so a
sensor can't stay locked forever. The stream itself keeps running when a
claim lapses; it just becomes free for someone else to take over, and if nobody
does within the sensor's idle_stop_minutes (5 by default, set by its controller),
it is stopped.
"""
import re
import threading
import time

from django.conf import settings

from geosensor.twin import SensorTwin

CLAIM_TTL_S = 60.0
IDLE_CHECK_S = 10.0
_SLUG_RE = re.compile(r'[^a-z0-9._-]+')


def slugify(text):
    return _SLUG_RE.sub('-', str(text).lower()).strip('-')[:60]


class ClaimError(Exception):
    """The sensor is controlled by someone else, or not by the caller."""


class Sensor:
    def __init__(self, slot, twin, meta):
        self.slot = slot
        self.twin = twin
        self.meta = meta          # name, device_id, location, registered, geophone_id ...
        self.owner = None         # {'email', 'name'}
        self.claimed_at = None
        self.heartbeat = 0.0
        self.unattended_since = None  # monotonic time the running stream lost its controller

    def owner_active(self, now=None):
        if not self.owner:
            return False
        return (now or time.monotonic()) - self.heartbeat < CLAIM_TTL_S

    def summary(self, user_email=None):
        twin = self.twin
        owner = self.owner if self.owner_active() else None
        return {
            'slot': self.slot,
            **self.meta,
            'mode': twin.mode,
            'paused': twin.paused,
            'controller': owner,
            'controlled_by_me': bool(owner and user_email and owner['email'] == user_email),
            'samples': twin.stats['samples'],
            'sent': twin.link['sent'],
            'needs_key': twin.requires_key and not twin.public_config()['sensor_key_hint'],
            'auto_stop_in_s': self.auto_stop_in(),
        }

    def unattended_from(self, now):
        """When the running stream lost its controller (None while someone controls it or it's idle)."""
        if self.twin.mode == 'idle' or self.owner_active(now):
            return None
        if self.owner:
            return self.heartbeat + CLAIM_TTL_S  # the claim lapsed then
        return self.unattended_since or now

    def auto_stop_in(self, now=None):
        now = now or time.monotonic()
        minutes = float(self.twin.config.get('idle_stop_minutes') or 0)
        since = self.unattended_from(now)
        if since is None or minutes <= 0:
            return None
        return max(0.0, round(since + minutes * 60.0 - now, 1))


class SensorHub:
    def __init__(self):
        self.lock = threading.RLock()
        self.sensors = {}

    @property
    def max_sensors(self):
        return int(getattr(settings, 'GEOSENSOR_MAX_SENSORS', 12))

    def get(self, slot):
        with self.lock:
            sensor = self.sensors.get(slot)
            if not sensor:
                raise KeyError(slot)
            return sensor

    def ensure(self, slot, meta):
        """Returns the sensor for slot, creating its twin on first use; refreshes its metadata."""
        with self.lock:
            sensor = self.sensors.get(slot)
            if sensor:
                for k in ('name', 'location_id', 'location_name', 'registered', 'geophone_id'):
                    if k in meta:
                        sensor.meta[k] = meta[k]
                return sensor
            if len(self.sensors) >= self.max_sensors:
                raise ValueError(f'this server runs at most {self.max_sensors} sensors at once')
            twin = SensorTwin(device_id=meta['device_id'], location_id=meta.get('location_id'),
                              name=meta.get('name'))
            # GeoPhone's registered sensors run only with their own key from GeoPhone.
            if meta.get('registered') and not meta.get('virtual'):
                twin.requires_key = True
                twin.expected_device_id = meta['device_id']
            sensor = Sensor(slot, twin, dict(meta))
            self.sensors[slot] = sensor
            return sensor

    def add_virtual(self, name=None):
        """Adds an unregistered test stream (for parallel runs beyond the registered sensors)."""
        with self.lock:
            n = 1
            while f'twin-{n:02d}' in self.sensors:
                n += 1
            device_id = f'geosensor-twin-{n:02d}'
            meta = {'name': name or f'Test stream {n}', 'device_id': device_id, 'location_id': 1,
                    'location_name': None, 'registered': False, 'virtual': True, 'geophone_id': None}
            return self.ensure(f'twin-{n:02d}', meta)

    def remove(self, slot, user):
        with self.lock:
            sensor = self.get(slot)
            if not sensor.meta.get('virtual'):
                raise ValueError('only test streams can be removed')
            self.require_control(slot, user)
            sensor.twin.stop()
            del self.sensors[slot]

    def summaries(self, user_email=None):
        with self.lock:
            return [s.summary(user_email) for s in self.sensors.values()]

    # ---- claims -----------------------------------------------------------------------------

    def claim(self, slot, user):
        with self.lock:
            sensor = self.get(slot)
            now = time.monotonic()
            if sensor.owner_active(now) and sensor.owner['email'] != user['email']:
                raise ClaimError(f"{sensor.owner.get('name') or sensor.owner['email']} is controlling this sensor")
            if not sensor.owner or sensor.owner['email'] != user['email']:
                sensor.claimed_at = time.time()
                sensor.twin.log(f"{user.get('name') or user['email']} took control.", 'success')
            sensor.owner = {'email': user['email'], 'name': user.get('name') or user['email']}
            sensor.heartbeat = now
            return sensor

    def release(self, slot, user):
        with self.lock:
            sensor = self.get(slot)
            if sensor.owner and sensor.owner['email'] == user['email']:
                sensor.twin.log(f"{sensor.owner['name']} released control.")
                sensor.owner = None
                sensor.unattended_since = time.monotonic()
            return sensor

    def release_all(self, user):
        with self.lock:
            for slot, sensor in self.sensors.items():
                if sensor.owner and sensor.owner['email'] == user['email']:
                    self.release(slot, user)

    def stop_unattended(self, now=None):
        """Stops streams nobody has controlled for their idle_stop_minutes. Returns the slots stopped."""
        now = now or time.monotonic()
        stopped = []
        with self.lock:
            sensors = list(self.sensors.values())
        for sensor in sensors:
            with self.lock:
                since = sensor.unattended_from(now)
                if since is None:
                    sensor.unattended_since = None
                    continue
                if not sensor.owner:
                    sensor.unattended_since = since
                left = sensor.auto_stop_in(now)
            if left is not None and left <= 0:
                minutes = sensor.twin.config.get('idle_stop_minutes')
                sensor.twin.stop()
                sensor.twin.log(f'Stopped after {minutes:g} min with nobody in control.', 'warning')
                with self.lock:
                    sensor.unattended_since = None
                stopped.append(sensor.slot)
        return stopped

    def _watch(self):
        while True:
            time.sleep(IDLE_CHECK_S)
            try:
                self.stop_unattended()
            except Exception as exc:  # keep watching whatever one sensor does
                print(f'[geosensor] idle check failed: {exc!r}')

    def touch(self, slot, user):
        """Keeps the caller's claim alive (called on every request they make for this sensor)."""
        with self.lock:
            sensor = self.sensors.get(slot)
            if sensor and sensor.owner and sensor.owner['email'] == user['email'] and sensor.owner_active():
                sensor.heartbeat = time.monotonic()

    def require_control(self, slot, user):
        with self.lock:
            sensor = self.get(slot)
            if not (sensor.owner_active() and sensor.owner['email'] == user['email']):
                if sensor.owner_active():
                    raise ClaimError(f"{sensor.owner.get('name') or sensor.owner['email']} is controlling this sensor")
                raise ClaimError('take control of this sensor first')
            sensor.heartbeat = time.monotonic()
            return sensor


_hub = None
_hub_lock = threading.Lock()


def get_hub():
    global _hub
    with _hub_lock:
        if _hub is None:
            _hub = SensorHub()
            threading.Thread(target=_hub._watch, name='sensor-idle-stop', daemon=True).start()
        return _hub
