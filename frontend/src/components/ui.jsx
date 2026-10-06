/** Shared building blocks so every panel looks like part of one instrument. */

export function Panel({ title, icon: Icon, accent = 'text-sky-400', right, children, className = '' }) {
  return (
    <section className={`bg-slate-900/80 rounded-xl border border-slate-800 shadow-xl flex flex-col min-w-0 ${className}`}>
      <div className="px-4 py-2.5 border-b border-slate-800 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-slate-200 font-semibold text-sm min-w-0">
          {Icon && <Icon className={`w-4 h-4 shrink-0 ${accent}`} />}
          <h2 className="truncate">{title}</h2>
        </div>
        {right}
      </div>
      <div className="p-4 flex-1 min-h-0">{children}</div>
    </section>
  );
}

export function Field({ label, hint, children }) {
  return (
    <label className="block space-y-1 min-w-0">
      <span className="text-[11px] font-medium text-slate-400 uppercase tracking-wider">{label}</span>
      {children}
      {hint && <span className="block text-[11px] text-slate-500">{hint}</span>}
    </label>
  );
}

export const inputCls =
  'block w-full px-3 py-1.5 border border-slate-700 rounded-lg bg-slate-950 text-slate-200 placeholder-slate-600 text-sm ' +
  'focus:outline-none focus:ring-2 focus:ring-sky-500 disabled:opacity-50';

export function Readout({ label, value, unit, tone = 'text-slate-100', sub }) {
  return (
    <div className="bg-slate-950/70 border border-slate-800 rounded-lg px-3 py-2 min-w-0">
      <div className="text-[10px] uppercase tracking-wider text-slate-500 truncate">{label}</div>
      <div className={`font-mono text-lg leading-tight tabular-nums ${tone}`}>
        {value}
        {unit && <span className="text-xs text-slate-500 ml-1">{unit}</span>}
      </div>
      {sub && <div className="text-[10px] text-slate-500 truncate">{sub}</div>}
    </div>
  );
}

export function Led({ on, color = 'bg-emerald-400', pulse }) {
  return (
    <span className="relative inline-flex h-2.5 w-2.5">
      {on && pulse && <span className={`animate-ping absolute inline-flex h-full w-full rounded-full ${color} opacity-60`} />}
      <span className={`relative inline-flex rounded-full h-2.5 w-2.5 ${on ? color : 'bg-slate-700'}`} />
    </span>
  );
}

export function Segmented({ value, options, onChange, disabled }) {
  return (
    <div className="inline-flex rounded-lg border border-slate-700 bg-slate-950 p-0.5">
      {options.map((o) => (
        <button
          key={String(o.value)}
          type="button"
          disabled={disabled}
          onClick={() => onChange(o.value)}
          className={`px-2.5 py-1 text-xs rounded-md transition-colors disabled:opacity-50 ${
            value === o.value ? 'bg-slate-700 text-white' : 'text-slate-400 hover:text-slate-200'
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
