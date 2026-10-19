import { useState } from 'react';
import { Radio, KeyRound, PlugZap } from 'lucide-react';
import { Panel, Field, Led, inputCls } from './ui';
import { api } from '../api';

/** Where the twin sends its batches (GeoPhone's live ingest), and the on-board trigger level. */
export default function LinkPanel({ config, link, device, onConfig, onLog }) {
  const [testing, setTesting] = useState(false);
  const [result, setResult] = useState(null);
  const [keyDraft, setKeyDraft] = useState('');
  const keyHint = config?.sensor_key_hint;
  // With a key, GeoPhone decides the sensor's identity: show it and lock the fields.
  const locked = !!keyHint;
  const identity = keyHint ? config?.identity : null;
  const saveKey = (value) => {
    onConfig({ sensor_key: value });
    setKeyDraft('');
  };
  const dest = config?.destination ?? '';
  const forwarding = !!dest;
  const healthy = forwarding && link?.last_status && link.last_status < 300;

  const test = async () => {
    setTesting(true);
    setResult(null);
    try {
      const r = await api.testLink(dest);
      setResult(r);
      onLog?.(
        r.ok ? `Destination answered HTTP ${r.status} in ${r.latency_ms} ms.` : `Destination check failed: ${r.error || `HTTP ${r.status}`}`,
        r.ok ? 'success' : 'error',
      );
    } catch (err) {
      setResult({ ok: false, error: err.message });
    } finally {
      setTesting(false);
    }
  };

  return (
    <Panel
      title="Uplink"
      icon={Radio}
      accent="text-indigo-400"
      right={
        <span className="flex items-center gap-1.5 text-[11px] text-slate-400">
          <Led on={healthy} pulse color={link?.last_error ? 'bg-red-400' : 'bg-emerald-400'} />
          {!forwarding ? 'local only' : link?.last_error ? link.last_error : healthy ? 'streaming' : 'idle'}
        </span>
      }
    >
      <div className="space-y-3">
        <Field label="Destination ingest URL" hint="GeoPhone: http://<desktop-ip>:8000/api/live/ingest/ · blank = don't forward">
          <div className="flex gap-1.5">
            <input
              className={inputCls}
              placeholder="http://192.168.1.40:8000/api/live/ingest/"
              value={dest}
              onChange={(e) => onConfig({ destination: e.target.value })}
            />
            <button
              type="button"
              disabled={!dest || testing}
              onClick={test}
              title="Check the destination answers"
              className="px-2.5 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 disabled:opacity-40"
            >
              <PlugZap className={`w-4 h-4 ${testing ? 'animate-pulse' : ''}`} />
            </button>
          </div>
        </Field>
        {result && (
          <div className={`text-[11px] ${result.ok ? 'text-emerald-400' : 'text-red-400'}`}>
            {result.ok ? `Reachable · HTTP ${result.status} · ${result.latency_ms} ms` : `Not reachable · ${result.error || `HTTP ${result.status}`}`}
          </div>
        )}
        <Field
          label="Sensor key"
          hint="From GeoPhone › Admin Panel › Sensors. With a key, GeoPhone files the data under that sensor and its station."
        >
          <div className="flex gap-1.5">
            <input
              type="password"
              autoComplete="off"
              className={inputCls}
              placeholder={keyHint ? `Key set (${keyHint}); paste a new one to replace it` : 'Paste the sensor key'}
              value={keyDraft}
              onChange={(e) => setKeyDraft(e.target.value)}
            />
            <button
              type="button"
              disabled={!keyDraft.trim()}
              onClick={() => saveKey(keyDraft.trim())}
              className="px-2.5 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800 disabled:opacity-40 text-xs"
            >
              Use
            </button>
            {keyHint && (
              <button
                type="button"
                onClick={() => saveKey('')}
                className="px-2.5 rounded-lg border border-slate-700 text-slate-400 hover:bg-slate-800 text-xs"
              >
                Clear
              </button>
            )}
          </div>
        </Field>
        {link?.sensor && (
          <div className="text-[11px] text-slate-400">
            GeoPhone sees this stream as <span className="text-slate-200 font-mono">{link.sensor.device_id}</span>
            {link.sensor.registered ? ' (registered sensor)' : ' (not registered)'}
          </div>
        )}
        {identity && (
          <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-[11px] bg-emerald-500/5 border border-emerald-500/30 rounded-lg px-3 py-2">
            {[
              ['Sensor', identity.name],
              ['Device ID', identity.device_id],
              ['Number', identity.number],
              ['Station', identity.location_name || (identity.location_id != null ? `#${identity.location_id}` : null)],
              ['Model', identity.model],
              ['Serial', identity.serial_number],
              ['Placed', identity.placed_at ? String(identity.placed_at).slice(0, 10) : null],
            ]
              .filter(([, v]) => v !== null && v !== undefined && v !== '')
              .map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="text-slate-500">{k}</dt>
                  <dd className="text-slate-200 font-mono truncate">{v}</dd>
                </div>
              ))}
          </dl>
        )}
        <div className="grid grid-cols-2 gap-2">
          <Field label="Device ID" hint={locked ? 'Set by the key; clear it to edit' : undefined}>
            <input
              className={inputCls}
              disabled={locked}
              value={config?.device_id ?? ''}
              onChange={(e) => onConfig({ device_id: e.target.value })}
            />
          </Field>
          <Field label="Location ID">
            <input
              type="number"
              disabled={locked}
              className={inputCls}
              value={config?.location_id ?? ''}
              onChange={(e) => onConfig({ location_id: e.target.value === '' ? null : Number(e.target.value) })}
            />
          </Field>
          <Field label="Batch (s)">
            <input
              type="number"
              min="0.2"
              step="0.1"
              className={inputCls}
              value={config?.batch_seconds ?? 1}
              onChange={(e) => onConfig({ batch_seconds: Number(e.target.value) })}
            />
          </Field>
          <Field label="Trigger (mV)">
            <input
              type="number"
              min="0"
              step="0.01"
              className={inputCls}
              value={config?.threshold_mv ?? 0.1}
              onChange={(e) => onConfig({ threshold_mv: Number(e.target.value) })}
            />
          </Field>
        </div>
        <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
          <KeyRound className={`w-3.5 h-3.5 ${device?.key_configured || keyHint ? 'text-emerald-400' : 'text-slate-500'}`} />
          {keyHint
            ? 'Sending with the sensor key from GeoPhone (Device ID and Location ID are set by GeoPhone)'
            : device?.key_configured
              ? 'X-Device-Key sent from the server’s .env (never shown here)'
              : 'No sensor key and no LIVE_INGEST_API_KEY in .env, so batches go without a key'}
        </div>
        <div className="grid grid-cols-4 gap-1.5 text-center">
          {[
            ['sent', link?.sent ?? 0, 'text-emerald-300'],
            ['failed', link?.failed ?? 0, link?.failed ? 'text-red-300' : 'text-slate-300'],
            ['dropped', link?.dropped ?? 0, link?.dropped ? 'text-amber-300' : 'text-slate-300'],
            ['latency', link?.last_latency_ms != null ? `${Math.round(link.last_latency_ms)}` : '—', 'text-slate-300'],
          ].map(([k, v, tone]) => (
            <div key={k} className="bg-slate-950/70 border border-slate-800 rounded-md py-1">
              <div className={`font-mono text-sm ${tone}`}>{v}</div>
              <div className="text-[10px] text-slate-500">{k === 'latency' ? 'ms' : k}</div>
            </div>
          ))}
        </div>
      </div>
    </Panel>
  );
}
