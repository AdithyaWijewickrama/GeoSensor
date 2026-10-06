/**
 * Thin client for the sensor twin API served by the GeoSensor Django backend.
 * Paths are relative, so the dashboard works from Django (port 8001) and from
 * the Vite dev server (which proxies /api to Django).
 */

async function request(path, options = {}) {
  const resp = await fetch(path, options);
  let body = null;
  try {
    body = await resp.json();
  } catch {
    body = null;
  }
  if (!resp.ok) {
    throw new Error((body && body.message) || `HTTP ${resp.status}`);
  }
  return body;
}

const post = (path, data) =>
  request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data ?? {}),
  });

export const api = {
  info: () => request('/api/twin/info/'),
  state: (since, events, logs) => {
    const q = new URLSearchParams({ events: String(events || 0), logs: String(logs || 0) });
    if (since !== null && since !== undefined) q.set('since', String(since));
    return request(`/api/twin/state/?${q}`);
  },
  config: (changes) => post('/api/twin/config/', changes),
  startLive: (config) => post('/api/twin/start/', { mode: 'live', config }),
  startReplay: (files, config) => post('/api/twin/start/', { mode: 'replay', files, config }),
  stop: () => post('/api/twin/stop/'),
  pause: (paused) => post('/api/twin/pause/', { paused }),
  seek: (index) => post('/api/twin/seek/', { index }),
  trigger: (type, gain, durationS) => post('/api/twin/trigger/', { type, gain, duration_s: durationS || null }),
  testLink: (destination) => post('/api/twin/test-link/', { destination }),
  library: () => request('/api/twin/library/'),
  upload: (files) => {
    const form = new FormData();
    for (const f of files) form.append('files', f);
    return request('/api/twin/upload/', { method: 'POST', body: form });
  },
  deleteUpload: (id) => post('/api/twin/upload/delete/', { id }),
};
