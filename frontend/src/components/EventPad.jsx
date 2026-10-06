import { useState } from 'react';
import { Zap, Mountain, Bomb, Hammer, HardHat, Footprints, TrainFront, Shuffle } from 'lucide-react';
import { Panel, Field, inputCls } from './ui';
import { EVENT_NAMES as NAMES, eventColor, formatMv } from '../dsp';

const ICONS = {
  natural_rockfall: Mountain,
  block_fall: Mountain,
  blast: Bomb,
  residual_scaling: Hammer,
  crew_activity: HardHat,
  footsteps: Footprints,
  train_passage: TrainFront,
};


/** Gain slider position (0..100) <-> gain, logarithmic from 0.1x to 30x. */
const toGain = (p) => 10 ** (-1 + (p / 100) * Math.log10(300));
const toPos = (g) => ((Math.log10(g) + 1) / Math.log10(300)) * 100;

/**
 * Fire any of the fitted event types into the running stream (live or replay),
 * and schedule random ones automatically.
 */
export default function EventPad({ types, running, config, onTrigger, onConfig }) {
  const [busy, setBusy] = useState(null);
  const [duration, setDuration] = useState('');
  const gain = config?.event_gain ?? 1;
  const autoTypes = config?.auto_event_types ?? [];

  const fire = async (type) => {
    setBusy(type);
    try {
      await onTrigger(type, gain, duration ? Number(duration) : null);
    } finally {
      setTimeout(() => setBusy(null), 250);
    }
  };

  const toggleAuto = (type) => {
    const next = autoTypes.includes(type) ? autoTypes.filter((t) => t !== type) : [...autoTypes, type];
    onConfig({ auto_event_types: next });
  };

  return (
    <Panel
      title="Event injector"
      icon={Zap}
      accent="text-amber-400"
      right={<span className="text-[11px] text-slate-500">{running ? 'adds to the running stream' : 'start the sensor first'}</span>}
    >
      {!types.length && (
        <p className="text-xs text-slate-500 mb-2">Loading event types from the backend… (is Django running on port 8001?)</p>
      )}
      <div className="grid grid-cols-2 sm:grid-cols-3 2xl:grid-cols-4 gap-2">
        {types.map((t) => {
          const Icon = ICONS[t.type] || Zap;
          const c = eventColor(t.type);
          return (
            <button
              key={t.type}
              type="button"
              disabled={!running}
              title={`${t.label}: ${t.description}\nLearned from: ${t.source}`}
              onClick={() => fire(t.type)}
              className={`group text-left rounded-lg border px-2.5 py-2 transition-all disabled:opacity-40 disabled:cursor-not-allowed
                ${busy === t.type ? 'scale-95' : 'hover:-translate-y-0.5'}`}
              style={{ borderColor: `${c}55`, background: busy === t.type ? `${c}33` : `${c}0d` }}
            >
              <div className="flex items-center gap-1.5">
                <Icon className="w-4 h-4 shrink-0" style={{ color: c }} />
                <span className="text-sm font-semibold text-slate-100 truncate">{NAMES[t.type] || t.label}</span>
              </div>
              <div className="text-[10px] text-slate-400 mt-0.5 truncate">
                {t.typical_peak_mv != null ? `~${formatMv(t.typical_peak_mv * gain)} peak` : 'physics model'}
              </div>
            </button>
          );
        })}
        <button
          type="button"
          disabled={!running}
          onClick={() => fire('random')}
          className="text-left rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 hover:-translate-y-0.5 transition-all disabled:opacity-40 disabled:cursor-not-allowed"
        >
          <div className="flex items-center gap-1.5">
            <Shuffle className="w-4 h-4 text-slate-300" />
            <span className="text-sm font-semibold text-slate-100">Random</span>
          </div>
          <div className="text-[10px] text-slate-400 mt-0.5">weighted field mix</div>
        </button>
      </div>

      <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 mt-4">
        <Field label={`Distance gain · ${gain.toFixed(gain < 1 ? 2 : 1)}x`} hint="1x = as recorded at the sensor; higher = closer">
          <input
            type="range"
            min="0"
            max="100"
            step="0.5"
            value={toPos(gain)}
            onChange={(e) => onConfig({ event_gain: Number(toGain(Number(e.target.value)).toFixed(2)) })}
            className="w-full accent-amber-400"
          />
        </Field>
        <Field label="Episode length (s)" hint="Footsteps, scaling, crew: blank = fitted length">
          <input type="number" min="1" max="600" placeholder="auto" value={duration} onChange={(e) => setDuration(e.target.value)} className={inputCls} />
        </Field>
      </div>

      <div className="mt-4 border-t border-slate-800 pt-3 space-y-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="text-[11px] font-medium text-slate-400 uppercase tracking-wider">Auto events every</span>
          <input
            type="number"
            min="0"
            className={`${inputCls} !w-20`}
            value={config?.auto_event_every_s ?? 0}
            onChange={(e) => onConfig({ auto_event_every_s: Number(e.target.value) })}
          />
          <span className="text-xs text-slate-500">s on average (0 = off)</span>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {types.map((t) => {
            const on = autoTypes.includes(t.type);
            return (
              <button
                key={t.type}
                type="button"
                onClick={() => toggleAuto(t.type)}
                className={`text-[11px] px-2 py-0.5 rounded-full border transition-colors ${on ? 'text-slate-900 font-semibold' : 'text-slate-400 border-slate-700'}`}
                style={on ? { background: eventColor(t.type), borderColor: eventColor(t.type) } : undefined}
              >
                {NAMES[t.type] || t.label}
              </button>
            );
          })}
          <span className="text-[11px] text-slate-500 self-center">{autoTypes.length ? '' : 'none picked = all types'}</span>
        </div>
      </div>
    </Panel>
  );
}

