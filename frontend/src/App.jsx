import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity, Cpu, Waves, Terminal, ListTree, Square, Play, FileSpreadsheet, Radio as RadioIcon, WifiOff, LogOut,
} from 'lucide-react';
import { api } from './api';
import { useTwin } from './useTwin';
import { EVENT_NAMES, eventColor, formatMv } from './dsp';
import Scope from './components/Scope';
import Spectrogram from './components/Spectrogram';
import EventPad from './components/EventPad';
import ReplayPanel from './components/ReplayPanel';
import LinkPanel from './components/LinkPanel';
import Login from './components/Login';
import SensorBar, { ControlStrip } from './components/SensorBar';
import { Panel, Readout, Led, Segmented } from './components/ui';

const WINDOWS = [5, 10, 30, 60, 120];
const SCALES = [
  { value: 'auto', label: 'Auto' },
  { value: 0.05, label: '±50µV' },
  { value: 0.5, label: '±0.5' },
  { value: 5, label: '±5' },
  { value: 50, label: '±50' },
  { value: 256, label: '±256' },
];

const clock = (ms) =>
  new Date(ms).toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit' });

function uptime(ms) {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return `${h ? `${h}h ` : ''}${m}m ${String(s % 60).padStart(2, '0')}s`;
}

/**
 * GeoSensor: digital twins of the rail-side geophone logger. The twins run in
 * the Django backend. When GeoPhone sign-in is configured, only GeoPhone users
 * get past the login screen.
 */
export default function App() {
  const [auth, setAuth] = useState(null);
  const [slot, setSlot] = useState(null);

  const check = useCallback(() => {
    api
      .authConfig()
      .then(setAuth)
      .catch(() => setTimeout(check, 2000));
  }, []);

  useEffect(() => {
    check();
    api.setUnauthorizedHandler(() => setAuth((a) => (a ? { ...a, user: null } : a)));
  }, [check]);

  if (!auth) {
    return <div className="min-h-screen bg-slate-950 flex items-center justify-center text-sm text-slate-500">Connecting to GeoSensor…</div>;
  }
  if (auth.auth_required && !auth.user) {
    return <Login clientId={auth.google_client_id} onSignedIn={(user) => setAuth((a) => ({ ...a, user }))} />;
  }
  const signOut = async () => {
    await api.signOut().catch(() => {});
    setSlot(null);
    check();
  };
  return <Dashboard key={slot || 'none'} slot={slot} onSelect={setSlot} user={auth.auth_required ? auth.user : null} onSignOut={signOut} />;
}

/**
 * One sensor's view: what it "sees" and, for whoever controls it, the controls:
 * live synthesis, replay of recorded CSVs, and injected events.
 */
function Dashboard({ slot, onSelect, user, onSignOut }) {
  const { state, events, logs, online, frame, buffer, clearLogs } = useTwin(slot);
  const [info, setInfo] = useState(null);
  const [localLogs, setLocalLogs] = useState([]);
  const [overrides, setOverrides] = useState({});
  const [source, setSource] = useState('live');
  const [windowS, setWindowS] = useState(30);
  const [scale, setScale] = useState('auto');
  const [units, setUnits] = useState('mV');
  const pending = useRef({});
  const timer = useRef(null);

  // The event types and sensor facts come from Django. If the page loads before
  // Django answers (npm run dev started first, or Django reloading), keep
  // retrying instead of leaving the event injector empty.
  useEffect(() => {
    if (info || !online) return undefined;
    let alive = true;
    let retry;
    const load = () =>
      api
        .info()
        .then((data) => alive && setInfo(data))
        .catch(() => {
          if (alive) retry = setTimeout(load, 2000);
        });
    load();
    return () => {
      alive = false;
      clearTimeout(retry);
    };
  }, [info, online]);

  useEffect(() => {
    if (state?.mode === 'replay') setSource('replay');
  }, [state?.mode]);

  const note = useCallback((message, level = 'info') => {
    setLocalLogs((prev) => [...prev, { seq: `l${Date.now()}${Math.random()}`, at: Date.now(), level, message }].slice(-100));
  }, []);

  // Edits show at once and are sent shortly after typing stops; polled state
  // doesn't overwrite a field while its change is still on its way.
  const config = useMemo(() => ({ ...(state?.config || {}), ...overrides }), [state?.config, overrides]);
  const onConfig = useCallback(
    (changes) => {
      setOverrides((o) => ({ ...o, ...changes }));
      pending.current = { ...pending.current, ...changes };
      clearTimeout(timer.current);
      timer.current = setTimeout(async () => {
        const sent = pending.current;
        pending.current = {};
        try {
          await api.config(sent);
        } catch (err) {
          note(`Setting not applied: ${err.message}`, 'error');
        }
        setOverrides((o) => {
          const next = { ...o };
          for (const k of Object.keys(sent)) if (!(k in pending.current)) delete next[k];
          return next;
        });
      }, 350);
    },
    [note],
  );

  const flushConfig = async () => {
    clearTimeout(timer.current);
    const sent = pending.current;
    pending.current = {};
    setOverrides((o) => {
      const next = { ...o };
      for (const k of Object.keys(sent)) delete next[k];
      return next;
    });
    return sent;
  };

  const startLive = async () => {
    try {
      await api.startLive(await flushConfig());
    } catch (err) {
      note(err.message, 'error');
    }
  };
  const startReplay = async (files) => {
    try {
      await api.startReplay(files, await flushConfig());
    } catch (err) {
      note(err.message, 'error');
    }
  };
  const stop = () => api.stop().catch((err) => note(err.message, 'error'));
  const trigger = (type, gain, duration) =>
    api.trigger(type, gain, duration).catch((err) => note(`Event not injected: ${err.message}`, 'error'));

  const sensor = state?.sensor;
  const canControl = !!sensor?.controlled_by_me;
  const mode = state?.mode || 'idle';
  const running = mode !== 'idle';
  const stats = state?.stats || {};
  const device = info?.device;
  const fs = device?.mean_rate_hz || 193;

  const allLogs = useMemo(
    () => [...logs, ...localLogs].sort((a, b) => a.at - b.at).slice(-300),
    [logs, localLogs],
  );
  const logBox = useRef(null);
  useEffect(() => {
    if (logBox.current) logBox.current.scrollTop = logBox.current.scrollHeight;
  }, [allLogs]);

  const timeline = useMemo(() => [...events].reverse().slice(0, 80), [events]);
  const modeStyle = {
    live: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/40',
    replay: 'bg-amber-500/15 text-amber-300 border-amber-500/40',
    idle: 'bg-slate-800 text-slate-400 border-slate-700',
  }[mode];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-300 font-sans p-3 md:p-5">
      <div className="max-w-[1600px] mx-auto space-y-4">
        {/* Header */}
        <header className="flex flex-wrap items-center gap-3 justify-between pb-3 border-b border-slate-800">
          <div className="flex items-center gap-3 min-w-0">
            <div className="p-2 bg-sky-500/10 rounded-lg border border-sky-500/20">
              <Activity className="w-6 h-6 text-sky-400" />
            </div>
            <div className="min-w-0">
              <h1 className="text-xl font-bold text-slate-100 leading-tight">GeoSensor</h1>
              <p className="text-xs text-slate-500 truncate">
                Geophone digital twin · <span className="font-mono">{config.device_id || '—'}</span>
              </p>
            </div>
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            {!online && (
              <span className="flex items-center gap-1.5 text-xs text-red-300 bg-red-500/10 border border-red-500/30 px-2.5 py-1 rounded-full">
                <WifiOff className="w-3.5 h-3.5" /> backend unreachable
              </span>
            )}
            <span className={`flex items-center gap-2 text-xs font-semibold uppercase tracking-wider px-3 py-1 rounded-full border ${modeStyle}`}>
              <Led on={running && !state?.paused} pulse color={mode === 'replay' ? 'bg-amber-400' : 'bg-emerald-400'} />
              {mode === 'idle' ? 'standby' : state?.paused ? 'paused' : mode}
              {running && state?.started_at && state?.server_time && (
                <span className="font-mono normal-case font-normal text-slate-400">{uptime(state.server_time - state.started_at)}</span>
              )}
            </span>
            {running && canControl && (
              <button
                type="button"
                onClick={stop}
                className="flex items-center gap-1.5 px-3 py-1 rounded-full border border-red-500/40 text-red-300 text-xs font-semibold hover:bg-red-500/10"
              >
                <Square className="w-3 h-3 fill-current" /> Stop sensor
              </button>
            )}
            {user && (
              <span className="flex items-center gap-2 text-xs text-slate-400 pl-1">
                {user.picture && <img src={user.picture} alt="" className="w-6 h-6 rounded-full" referrerPolicy="no-referrer" />}
                <span className="hidden sm:inline max-w-[140px] truncate">{user.name}</span>
                <button type="button" title="Sign out" onClick={onSignOut} className="p-1 rounded hover:text-slate-200">
                  <LogOut className="w-4 h-4" />
                </button>
              </span>
            )}
          </div>
        </header>

        <SensorBar selected={slot} onSelect={onSelect} current={sensor} onLog={note} />
        <ControlStrip
          sensor={sensor}
          needsKey={!!state?.key_required && !state?.activated}
          idleStopMinutes={config.idle_stop_minutes}
          onIdleStop={(minutes) => onConfig({ idle_stop_minutes: minutes })}
          onActivate={(key) => api.config({ sensor_key: key }).catch((err) => note(err.message, 'error'))}
          onLog={note}
        />

        {/* Sensor + scope. On phones only the signal shows here, pinned to the top while you scroll to the controls. */}
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-4 max-lg:sticky max-lg:top-0 max-lg:z-30">
          <Panel title="Sensor" icon={Cpu} accent="text-emerald-400" className="xl:col-span-3 max-lg:hidden">
            <div className="grid grid-cols-2 gap-2">
              <Readout label="Sample rate" value={stats.rate_hz ? stats.rate_hz.toFixed(1) : '—'} unit="Hz" sub="jittered, like the logger" />
              <Readout label="Noise / RMS 1 s" value={stats.rms_mv != null && running ? formatMv(stats.rms_mv) : '—'} sub={device ? `floor ${device.baseline_rms_uv} µV` : ''} />
              <Readout
                label="Peak 1 s"
                value={running ? formatMv(stats.peak_1s_mv || 0) : '—'}
                tone={(stats.peak_1s_mv || 0) > (config.threshold_mv || 0.1) ? 'text-amber-300' : 'text-slate-100'}
                sub={`trigger at ${formatMv(config.threshold_mv ?? 0.1)}`}
              />
              <Readout label="Peak (run)" value={running || stats.samples ? formatMv(stats.peak_mv || 0) : '—'} />
              <Readout label="Samples" value={(stats.samples || 0).toLocaleString()} />
              <Readout
                label="Clipped"
                value={stats.clipped || 0}
                tone={stats.clipped ? 'text-red-300' : 'text-slate-100'}
                sub={device ? `at ±${device.range_mv} mV` : ''}
              />
            </div>
            {device && (
              <dl className="mt-3 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[11px]">
                <dt className="text-slate-500">ADC</dt>
                <dd className="text-slate-300">{device.adc}, ±{device.range_mv} mV</dd>
                <dt className="text-slate-500">LSB</dt>
                <dd className="text-slate-300 font-mono">{device.lsb_uv} µV</dd>
                <dt className="text-slate-500">Timing</dt>
                <dd className="text-slate-300">{device.mean_rate_hz} Hz mean, 5–6 ms steps with dropouts</dd>
                <dt className="text-slate-500">Model</dt>
                <dd className="text-slate-300">fitted to Aug 2026 field recordings{device.model_trained ? ` (fitted ${String(device.model_trained).slice(0, 10)})` : ''}</dd>
                {state?.replay?.recorded_time && (
                  <>
                    <dt className="text-slate-500">Logger clock</dt>
                    <dd className="text-amber-300 font-mono">{state.replay.recorded_time}</dd>
                  </>
                )}
              </dl>
            )}
          </Panel>

          <Panel
            title="Geophone signal"
            icon={Waves}
            className="xl:col-span-9 max-lg:!bg-slate-900 max-lg:shadow-2xl max-lg:shadow-black max-lg:rounded-t-none"
            right={
              <div className="flex flex-wrap items-center gap-1.5 justify-end">
                <Segmented value={windowS} options={WINDOWS.map((w) => ({ value: w, label: `${w}s` }))} onChange={setWindowS} />
                <span className="hidden sm:contents">
                  <Segmented value={scale} options={SCALES} onChange={setScale} />
                  <Segmented value={units} options={[{ value: 'mV', label: 'mV' }, { value: 'counts', label: 'counts' }]} onChange={setUnits} />
                </span>
              </div>
            }
          >
            {/* Phones: the Sensor panel is hidden, so its key readouts ride along here. */}
            <div className="lg:hidden flex justify-between gap-2 text-[11px] font-mono text-slate-400 mb-1.5">
              <span>{stats.rate_hz ? `${stats.rate_hz.toFixed(0)} Hz` : '— Hz'}</span>
              <span>rms {running && stats.rms_mv != null ? formatMv(stats.rms_mv) : '—'}</span>
              <span className={(stats.peak_1s_mv || 0) > (config.threshold_mv || 0.1) ? 'text-amber-300' : ''}>
                peak {running ? formatMv(stats.peak_1s_mv || 0) : '—'}
              </span>
              {stats.clipped ? <span className="text-red-300">clip {stats.clipped}</span> : null}
            </div>
            <div className="h-[170px] sm:h-[300px]">
              <Scope
                buffer={buffer}
                frame={frame}
                windowS={windowS}
                scale={scale}
                units={units}
                threshold={config.threshold_mv ?? 0.1}
                events={events}
                device={device}
              />
            </div>
            <div className="h-[70px] sm:h-[150px] mt-2 sm:mt-3">
              <Spectrogram buffer={buffer} frame={frame} windowS={windowS} fs={fs} />
            </div>
            <div className="hidden sm:flex flex-wrap gap-x-4 gap-y-1 mt-2 text-[11px] text-slate-500">
              <span><span className="inline-block w-3 h-0.5 bg-sky-400 align-middle mr-1" />signal</span>
              <span><span className="inline-block w-3 border-t border-dashed border-yellow-400 align-middle mr-1" />on-board trigger level</span>
              <span><span className="text-yellow-400">▲</span> on-board trigger</span>
              <span><span className="text-pink-400">◆</span> server detection</span>
              <span>shaded = injected event</span>
              <span className="ml-auto">spectrogram 0–{Math.round(fs / 2)} Hz · right: newest spectrum</span>
            </div>
          </Panel>
        </div>

        {/* Controls: only the sensor's controller can use them; everyone else watches. */}
        <fieldset disabled={!canControl} className={`min-w-0 border-0 p-0 m-0 ${canControl ? '' : 'opacity-60'}`}>
        <div className="grid grid-cols-1 lg:grid-cols-2 xl:grid-cols-12 gap-4">
          <Panel
            title="Signal source"
            icon={source === 'live' ? RadioIcon : FileSpreadsheet}
            accent={source === 'live' ? 'text-emerald-400' : 'text-amber-400'}
            className="xl:col-span-5 lg:row-span-2"
            right={
              <Segmented
                value={source}
                options={[{ value: 'live', label: 'Live synthesis' }, { value: 'replay', label: 'Replay recordings' }]}
                onChange={setSource}
              />
            }
          >
            {source === 'live' ? (
              <div className="space-y-3">
                <p className="text-sm text-slate-400">
                  The twin generates the logger&apos;s stream in real time: whole ADC codes on the ±256 mV range, about one count of
                  background noise with its slow wander, and the logger&apos;s own uneven sample spacing. Inject events from the event
                  injector, or let them arrive on their own.
                </p>
                {mode === 'live' ? (
                  <button
                    type="button"
                    onClick={stop}
                    className="w-full flex items-center justify-center gap-2 py-2.5 rounded-lg border border-slate-700 text-red-300 font-semibold hover:bg-slate-800"
                  >
                    <Square className="w-4 h-4 fill-current" /> Stop live sensor
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={startLive}
                    className="w-full flex items-center justify-center gap-2 py-2.5 rounded-lg bg-emerald-600 text-white font-semibold hover:bg-emerald-500 shadow-lg shadow-emerald-900/40"
                  >
                    <Play className="w-4 h-4 fill-current" /> {mode === 'replay' ? 'Switch to live sensor' : 'Start live sensor'}
                  </button>
                )}
              </div>
            ) : (
              <div className="h-[520px]">
                <ReplayPanel
                  state={state}
                  speeds={info?.replay_speeds}
                  config={config}
                  onConfig={onConfig}
                  onStart={startReplay}
                  onStop={stop}
                  onLog={note}
                />
              </div>
            )}
          </Panel>

          <div className="xl:col-span-4 max-lg:order-first">
            <EventPad types={info?.event_types || []} running={running} config={config} onTrigger={trigger} onConfig={onConfig} />
          </div>
          <div className="xl:col-span-3">
            <LinkPanel config={config} link={state?.link} device={{ ...device, key_configured: !!state?.key_source }} onConfig={onConfig} onLog={note} />
          </div>

          <Panel title="Event timeline" icon={ListTree} accent="text-pink-400" className="xl:col-span-7">
            <div className="max-h-56 overflow-y-auto custom-scrollbar -mx-1">
              {!timeline.length ? (
                <p className="text-sm text-slate-500 px-1">Injected events and detections will be listed here.</p>
              ) : (
                <table className="w-full text-xs">
                  <tbody>
                    {timeline.map((ev) => (
                      <tr key={ev.seq} className="border-b border-slate-800/60 last:border-0">
                        <td className="py-1 px-1 font-mono text-slate-500 whitespace-nowrap">{ev.start_ms ? clock(ev.start_ms) : ''}</td>
                        <td className="py-1 px-1 whitespace-nowrap">
                          {ev.kind === 'injected' ? (
                            <span className="px-1.5 rounded text-[10px] font-semibold text-slate-900" style={{ background: eventColor(ev.type) }}>
                              injected · {ev.source}
                            </span>
                          ) : (
                            <span className={`px-1.5 rounded text-[10px] font-semibold ${ev.source === 'server' ? 'bg-pink-400 text-slate-900' : 'bg-yellow-400 text-slate-900'}`}>
                              {ev.source === 'server' ? 'server' : 'trigger'}
                            </span>
                          )}
                        </td>
                        <td className="py-1 px-1 text-slate-200">
                          {ev.kind === 'injected' ? EVENT_NAMES[ev.type] || ev.label : ev.label}
                          {ev.detail && <span className="text-slate-500"> · {ev.detail}</span>}
                          {ev.confidence != null && <span className="text-slate-500"> · {(ev.confidence * 100).toFixed(0)}%</span>}
                        </td>
                        <td className="py-1 px-1 text-right font-mono text-slate-400 whitespace-nowrap">
                          {ev.peak_mv != null ? formatMv(Number(ev.peak_mv)) : ''}
                        </td>
                        <td className="py-1 px-1 text-right font-mono text-slate-500 whitespace-nowrap">
                          {ev.end_ms && ev.start_ms ? `${((ev.end_ms - ev.start_ms) / 1000).toFixed(1)}s` : ''}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          </Panel>
        </div>
        </fieldset>

        {/* Console */}
        <section className="bg-black rounded-xl border border-slate-800 overflow-hidden flex flex-col h-52 font-mono text-xs">
          <div className="px-4 py-1.5 bg-slate-900/80 border-b border-slate-800 flex items-center justify-between">
            <div className="flex items-center gap-2 text-slate-400">
              <Terminal className="w-4 h-4" />
              <span className="uppercase tracking-wider font-semibold">Sensor log</span>
            </div>
            <button
              type="button"
              onClick={() => {
                clearLogs();
                setLocalLogs([]);
              }}
              className="text-slate-500 hover:text-slate-300"
            >
              Clear
            </button>
          </div>
          <div ref={logBox} className="flex-1 p-3 overflow-y-auto space-y-1 custom-scrollbar">
            {allLogs.map((l) => (
              <div key={l.seq} className="flex gap-3">
                <span className="text-slate-600 shrink-0">{clock(l.at)}</span>
                <span
                  className={
                    l.level === 'error'
                      ? 'text-red-400'
                      : l.level === 'warning'
                        ? 'text-yellow-400'
                        : l.level === 'success'
                          ? 'text-emerald-400'
                          : l.level === 'event'
                            ? 'text-pink-300'
                            : 'text-sky-300'
                  }
                >
                  {l.message}
                </span>
              </div>
            ))}
          </div>
        </section>
      </div>
      <style>{`
        .custom-scrollbar::-webkit-scrollbar { width: 8px; }
        .custom-scrollbar::-webkit-scrollbar-track { background: transparent; }
        .custom-scrollbar::-webkit-scrollbar-thumb { background: #334155; border-radius: 4px; }
      `}</style>
    </div>
  );
}
