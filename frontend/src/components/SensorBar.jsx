import { useCallback, useEffect, useState } from 'react';
import { Plus, Lock, Unlock, Eye, Gamepad2, Trash2, MapPin, KeyRound } from 'lucide-react';
import { api } from '../api';
import { Led } from './ui';

const MODE_TONE = {
  live: 'bg-emerald-400',
  replay: 'bg-amber-400',
  idle: 'bg-slate-600',
};

/**
 * The sensors you can pick: GeoPhone's registered sensors you may see, plus
 * test streams for parallel runs. Shows who controls each one.
 */
export default function SensorBar({ selected, onSelect, current, onLog }) {
  const [data, setData] = useState(null);

  const load = useCallback(async () => {
    try {
      const d = await api.sensors();
      setData(d);
      if (d.error) onLog?.(d.error, 'error');
    } catch (err) {
      if (err.status !== 401) onLog?.(`Could not list sensors: ${err.message}`, 'error');
    }
  }, [onLog]);

  useEffect(() => {
    load();
    const t = setInterval(load, 4000);
    return () => clearInterval(t);
  }, [load]);

  const sensors = data?.sensors || [];

  useEffect(() => {
    if (!selected && sensors.length) onSelect(sensors[0].slot);
  }, [selected, sensors, onSelect]);

  const addStream = async () => {
    try {
      const { slot } = await api.addTestStream();
      await load();
      onSelect(slot);
    } catch (err) {
      onLog?.(err.message, 'error');
    }
  };

  return (
    <div className="flex gap-2 overflow-x-auto pb-1 custom-scrollbar">
      {sensors.map((s) => {
        const live = current && current.slot === s.slot ? current : s;
        const mine = live.controlled_by_me;
        const taken = live.controller && !mine;
        const active = s.slot === selected;
        return (
          <button
            key={s.slot}
            type="button"
            onClick={() => onSelect(s.slot)}
            className={`shrink-0 text-left rounded-xl border px-3 py-2 min-w-[190px] max-w-[240px] transition-colors ${
              active ? 'border-sky-500/70 bg-sky-500/10' : 'border-slate-800 bg-slate-900/70 hover:border-slate-600'
            }`}
          >
            <div className="flex items-center gap-2">
              <Led on={live.mode !== 'idle'} pulse color={MODE_TONE[live.mode] || 'bg-slate-600'} />
              <span className="text-sm font-semibold text-slate-100 truncate">{s.name}</span>
            </div>
            <div className="text-[11px] text-slate-500 truncate font-mono">{s.device_id}</div>
            <div className="flex items-center gap-1.5 text-[11px] mt-1">
              {s.location_name && (
                <span className="flex items-center gap-0.5 text-slate-400 truncate">
                  <MapPin className="w-3 h-3" />
                  {s.location_name}
                </span>
              )}
              {s.virtual && <span className="text-slate-500">test stream</span>}
              {s.has_key === false ? (
                <span className="text-slate-500 shrink-0" title="Create a key for it in GeoPhone › Admin › Sensors">no key yet</span>
              ) : (
                live.needs_key && (
                  <span className="flex items-center gap-0.5 text-amber-300 shrink-0" title="Needs its key from GeoPhone to run">
                    <KeyRound className="w-3 h-3" /> key
                  </span>
                )
              )}
              <span
                className={`ml-auto flex items-center gap-1 shrink-0 ${mine ? 'text-emerald-300' : taken ? 'text-amber-300' : 'text-slate-500'}`}
              >
                {mine ? <Gamepad2 className="w-3 h-3" /> : taken ? <Lock className="w-3 h-3" /> : <Unlock className="w-3 h-3" />}
                {mine ? 'you' : taken ? live.controller.name.split(' ')[0] : 'free'}
              </span>
            </div>
          </button>
        );
      })}
      {data && (
        <button
          type="button"
          onClick={addStream}
          disabled={data.running >= data.max_sensors}
          title="Add a test stream to run alongside the others (parallel load test)"
          className="shrink-0 rounded-xl border border-dashed border-slate-700 px-3 py-2 text-slate-400 hover:text-slate-200 hover:border-slate-500 disabled:opacity-40 flex items-center gap-1.5 text-sm"
        >
          <Plus className="w-4 h-4" /> Test stream
        </button>
      )}
      {data && !sensors.length && (
        <span className="self-center text-sm text-slate-500 px-2">No sensors you can see yet. Register one in GeoPhone, or add a test stream.</span>
      )}
    </div>
  );
}

/** The bar under the header: whether you control the selected sensor, and the buttons to change that. */
function minutesLeft(s) {
  if (s == null) return null;
  const m = Math.ceil(s / 60);
  return m <= 1 ? 'under a minute' : `${m} min`;
}

export function ControlStrip({ sensor, needsKey, idleStopMinutes, onIdleStop, onActivate, onChanged, onLog }) {
  const [key, setKey] = useState('');
  if (!sensor) return null;
  const mine = sensor.controlled_by_me;
  const taken = sensor.controller && !mine;
  const act = async (fn) => {
    try {
      await fn();
      onChanged?.();
    } catch (err) {
      onLog?.(err.message, 'error');
    }
  };
  return (
    <div
      className={`flex flex-wrap items-center gap-2 rounded-xl border px-3 py-2 text-sm ${
        mine ? 'border-emerald-500/40 bg-emerald-500/5' : taken ? 'border-amber-500/40 bg-amber-500/5' : 'border-slate-800 bg-slate-900/60'
      }`}
    >
      {mine ? (
        <>
          <Gamepad2 className="w-4 h-4 text-emerald-300" />
          <span className="text-slate-200">You control {sensor.name}. Others can watch.</span>
          <label className="flex items-center gap-1.5 text-[11px] text-slate-400">
            Stop after
            <input
              type="number"
              min="0"
              max="1440"
              value={idleStopMinutes ?? 5}
              onChange={(e) => onIdleStop(e.target.value === '' ? 0 : Number(e.target.value))}
              className="w-14 px-1.5 py-0.5 border border-slate-700 rounded bg-slate-950 text-slate-200 text-xs"
            />
            min with nobody in control (0 = never). You can sign out and it keeps running until then.
          </label>
          <span className="ml-auto flex gap-2">
            {sensor.virtual && (
              <button type="button" onClick={() => act(api.remove)} className="flex items-center gap-1 px-2.5 py-1 rounded-lg border border-slate-700 text-slate-400 hover:text-red-300">
                <Trash2 className="w-3.5 h-3.5" /> Remove
              </button>
            )}
            <button type="button" onClick={() => act(api.release)} className="px-2.5 py-1 rounded-lg border border-slate-700 text-slate-300 hover:bg-slate-800">
              Release control
            </button>
          </span>
          {needsKey && sensor.has_key === false && (
            <div className="w-full flex items-center gap-2 border-t border-emerald-500/20 pt-2 mt-1 text-xs text-amber-200">
              <KeyRound className="w-4 h-4 text-amber-300" />
              This sensor has no key in GeoPhone yet. Create one in GeoPhone › Admin › Sensors, then paste it here.
            </div>
          )}
          {needsKey && sensor.has_key !== false && (
            <form
              className="w-full flex flex-wrap items-center gap-2 border-t border-emerald-500/20 pt-2 mt-1"
              onSubmit={(e) => {
                e.preventDefault();
                if (key.trim()) {
                  onActivate(key.trim());
                  setKey('');
                }
              }}
            >
              <KeyRound className="w-4 h-4 text-amber-300" />
              <span className="text-amber-200 text-xs">This GeoPhone sensor needs its key to run. Copy it from GeoPhone › Admin › Sensors.</span>
              <input
                type="password"
                autoComplete="off"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                placeholder="gph_…"
                className="flex-1 min-w-[160px] px-3 py-1 border border-slate-700 rounded-lg bg-slate-950 text-slate-200 placeholder-slate-600 text-sm focus:outline-none focus:ring-2 focus:ring-amber-500"
              />
              <button type="submit" disabled={!key.trim()} className="px-3 py-1 rounded-lg bg-amber-600 text-white font-semibold hover:bg-amber-500 disabled:opacity-40">
                Activate
              </button>
            </form>
          )}
        </>
      ) : taken ? (
        <>
          <Eye className="w-4 h-4 text-amber-300" />
          <span className="text-slate-200">
            Watching. <span className="text-amber-200">{sensor.controller.name}</span> is controlling {sensor.name}.
          </span>
        </>
      ) : (
        <>
          <Eye className="w-4 h-4 text-slate-400" />
          <span className="text-slate-300">
            Watching {sensor.name}. Nobody is controlling it.
            {sensor.auto_stop_in_s != null && (
              <span className="text-amber-300"> It stops in {minutesLeft(sensor.auto_stop_in_s)} unless someone takes control.</span>
            )}
          </span>
          <button
            type="button"
            onClick={() => act(api.claim)}
            className="ml-auto flex items-center gap-1.5 px-3 py-1 rounded-lg bg-sky-600 text-white font-semibold hover:bg-sky-500"
          >
            <Gamepad2 className="w-4 h-4" /> Take control
          </button>
        </>
      )}
    </div>
  );
}
