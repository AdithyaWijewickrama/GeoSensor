/**
 * Client for the GeoSensor backend. Paths are relative, so the dashboard works
 * from Django (port 8001 / the Hugging Face Space) and from the Vite dev server
 * (which proxies /api to Django).
 *
 * Sensor commands go to the sensor picked with api.useSensor(slot). POSTs carry
 * Django's CSRF token; a 401 means the sign-in lapsed and fires onUnauthorized.
 */

let currentSlot = null;
let onUnauthorized = null;

function csrfToken() {
  const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : '';
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

async function request(path, options = {}) {
  const resp = await fetch(path, { credentials: 'same-origin', ...options });
  let body = null;
  try {
    body = await resp.json();
  } catch {
    body = null;
  }
  if (!resp.ok) {
    if (resp.status === 401 && onUnauthorized) onUnauthorized();
    throw new ApiError((body && body.message) || `HTTP ${resp.status}`, resp.status);
  }
  return body;
}

const post = (path, data) =>
  request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrfToken() },
    body: JSON.stringify(data ?? {}),
  });

const s = (rest) => `/api/sensors/${encodeURIComponent(currentSlot)}/${rest}`;

export const api = {
  useSensor: (slot) => {
    currentSlot = slot;
  },
  setUnauthorizedHandler: (fn) => {
    onUnauthorized = fn;
  },

  // Sign-in
  authConfig: () => request('/api/auth/config/'),
  signIn: (credential) => post('/api/auth/google/', { credential }),
  signOut: () => post('/api/auth/logout/'),

  // Sensors
  sensors: () => request('/api/sensors/'),
  addTestStream: () => post('/api/sensors/add/'),
  info: () => request('/api/twin/info/'),

  // The selected sensor
  state: (since, events, logs) => {
    const q = new URLSearchParams({ events: String(events || 0), logs: String(logs || 0) });
    if (since !== null && since !== undefined) q.set('since', String(since));
    return request(`${s('state/')}?${q}`);
  },
  claim: () => post(s('claim/')),
  release: () => post(s('release/')),
  remove: () => post(s('remove/')),
  config: (changes) => post(s('config/'), changes),
  startLive: (config) => post(s('start/'), { mode: 'live', config }),
  startReplay: (files, config) => post(s('start/'), { mode: 'replay', files, config }),
  stop: () => post(s('stop/')),
  pause: (paused) => post(s('pause/'), { paused }),
  seek: (index) => post(s('seek/'), { index }),
  trigger: (type, gain, durationS) => post(s('trigger/'), { type, gain, duration_s: durationS || null }),
  testLink: (destination) => post(s('test-link/'), { destination }),

  // Recordings (shared by all sensors)
  library: () => request('/api/twin/library/'),
  upload: (files) => {
    const form = new FormData();
    for (const f of files) form.append('files', f);
    return request('/api/twin/upload/', { method: 'POST', body: form, headers: { 'X-CSRFToken': csrfToken() } });
  },
  deleteUpload: (id) => post('/api/twin/upload/delete/', { id }),
};
