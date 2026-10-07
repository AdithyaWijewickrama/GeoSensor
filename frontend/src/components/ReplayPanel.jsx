import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  FolderOpen, Upload, RefreshCw, ChevronRight, ChevronDown, Trash2, Play, Pause, Square, Repeat, Search, X, BookMarked,
} from 'lucide-react';
import { api } from '../api';
import { EVENT_NAMES, eventColor } from '../dsp';
import { Segmented, inputCls } from './ui';

const hhmmss = (iso) => (iso ? iso.slice(11, 19) : '');

const SOURCES = [
  { value: 'all', label: 'All' },
  { value: 'files', label: 'Files' },
  { value: 'geophone', label: 'GeoPhone' },
];

/**
 * Pick recordings (from the field-data folder, uploaded ones, or the batches
 * stored in GeoPhone's database), then replay them through the twin back to
 * back. Files the field log places an event in are tagged, and a logged event
 * can be picked directly.
 */
export default function ReplayPanel({ state, speeds, config, onConfig, onStart, onStop, onLog }) {
  const [lib, setLib] = useState(null);
  const [loading, setLoading] = useState(false);
  const [selected, setSelected] = useState(() => new Set());
  const [open, setOpen] = useState(() => new Set());
  const [query, setQuery] = useState('');
  const [onlyEvents, setOnlyEvents] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [showKnown, setShowKnown] = useState(false);
  const [source, setSource] = useState('all');
  const lastClicked = useRef(null);
  const fileInput = useRef(null);

  const replaying = state?.mode === 'replay';
  const replay = state?.replay;

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setLib(await api.library());
    } catch (err) {
      onLog?.(`Could not list recordings: ${err.message}`, 'error');
    } finally {
      setLoading(false);
    }
  }, [onLog]);

  useEffect(() => {
    load();
  }, [load]);

  const allFiles = useMemo(() => (lib ? lib.days.flatMap((d) => d.files) : []), [lib]);
  // The field folder and GeoPhone usually hold the same minutes, so offer a source filter when both are listed.
  const mixed = useMemo(() => new Set(allFiles.map((f) => f.source === 'geophone')).size > 1, [allFiles]);
  const inSource = useCallback(
    (f) => !mixed || source === 'all' || (source === 'geophone') === (f.source === 'geophone'),
    [mixed, source],
  );

  const days = useMemo(() => {
    if (!lib) return [];
    const q = query.trim().toLowerCase();
    return lib.days
      .map((d) => ({
        ...d,
        files: d.files.filter(
          (f) =>
            inSource(f) &&
            (!onlyEvents || f.events.length) &&
            (!q || f.name.toLowerCase().includes(q) || f.events.some((e) => e.includes(q))),
        ),
      }))
      .filter((d) => d.files.length);
  }, [lib, query, onlyEvents, inSource]);

  const visible = useMemo(() => days.flatMap((d) => (open.has(d.day) || query ? d.files : [])), [days, open, query]);

  const toggleFile = (id, shift) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (shift && lastClicked.current) {
        const a = visible.findIndex((f) => f.id === lastClicked.current);
        const b = visible.findIndex((f) => f.id === id);
        if (a !== -1 && b !== -1) {
          const on = !prev.has(id);
          for (const f of visible.slice(Math.min(a, b), Math.max(a, b) + 1)) {
            if (on) next.add(f.id);
            else next.delete(f.id);
          }
          return next;
        }
      }
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
    lastClicked.current = id;
  };

  const toggleDay = (day) => {
    const ids = day.files.map((f) => f.id);
    setSelected((prev) => {
      const next = new Set(prev);
      const all = ids.every((id) => next.has(id));
      for (const id of ids) {
        if (all) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  };

  /** Select the files covering a logged event, plus a minute either side for context. */
  const pickKnown = (ev) => {
    const s = new Date(`${ev.start}Z`).getTime() - 60_000;
    const e = new Date(`${ev.end}Z`).getTime() + 60_000;
    const ids = allFiles
      .filter((f) => inSource(f) && f.start && new Date(`${f.end}Z`).getTime() > s && new Date(`${f.start}Z`).getTime() < e)
      .map((f) => f.id);
    if (!ids.length) {
      onLog?.(`No recordings cover the ${ev.label} at ${ev.start.replace('T', ' ')}.`, 'warning');
      return;
    }
    setSelected(new Set(ids));
    setOpen((prev) => new Set(prev).add(ev.start.slice(0, 10)));
    onLog?.(`Selected ${ids.length} file(s) around: ${ev.note || ev.label}`);
  };

  const upload = async (fileList) => {
    const files = [...fileList].filter((f) => f.name.toLowerCase().endsWith('.csv'));
    if (!files.length) {
      onLog?.('Drop .csv files to add them.', 'warning');
      return;
    }
    try {
      const res = await api.upload(files);
      for (const e of res.errors || []) onLog?.(e, 'warning');
      onLog?.(`Uploaded ${res.saved.length} file(s).`, 'success');
      await load();
      setSelected((prev) => {
        const next = new Set(prev);
        for (const f of res.saved) next.add(f.id);
        return next;
      });
      setOpen((prev) => {
        const next = new Set(prev);
        for (const f of res.saved) next.add(f.day || 'Other files');
        return next;
      });
    } catch (err) {
      onLog?.(`Upload failed: ${err.message}`, 'error');
    }
  };

  const removeUpload = async (id) => {
    try {
      await api.deleteUpload(id);
      setSelected((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
      await load();
    } catch (err) {
      onLog?.(err.message, 'error');
    }
  };

  // Replay in listing (time) order, whatever order they were clicked in.
  const playlist = allFiles.filter((f) => selected.has(f.id)).map((f) => f.id);

  return (
    <div
      className={`flex flex-col gap-3 h-full ${dragging ? 'ring-2 ring-amber-400/60 rounded-lg' : ''}`}
      onDragOver={(e) => {
        e.preventDefault();
        setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        upload(e.dataTransfer.files);
      }}
    >
      {/* Transport */}
      <div className="flex flex-wrap items-center gap-2">
        {!replaying ? (
          <button
            type="button"
            disabled={!playlist.length}
            onClick={() => onStart(playlist)}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-600 text-white text-sm font-semibold hover:bg-amber-500 disabled:opacity-40 disabled:cursor-not-allowed"
          >
            <Play className="w-4 h-4 fill-current" /> Replay {playlist.length || ''} file{playlist.length === 1 ? '' : 's'}
          </button>
        ) : (
          <>
            <button
              type="button"
              onClick={() => api.pause(!state.paused)}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-700 text-sm text-slate-200 hover:bg-slate-800"
            >
              {state.paused ? <Play className="w-4 h-4" /> : <Pause className="w-4 h-4" />} {state.paused ? 'Resume' : 'Pause'}
            </button>
            <button
              type="button"
              onClick={onStop}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-700 text-sm text-red-300 hover:bg-slate-800"
            >
              <Square className="w-4 h-4 fill-current" /> Stop
            </button>
          </>
        )}
        <Segmented
          value={config?.replay_speed ?? 1}
          options={(speeds || [1]).map((s) => ({ value: s, label: `${s}x` }))}
          onChange={(v) => onConfig({ replay_speed: v })}
        />
        <button
          type="button"
          title="Loop the playlist"
          onClick={() => onConfig({ replay_loop: !config?.replay_loop })}
          className={`p-1.5 rounded-lg border ${config?.replay_loop ? 'border-amber-500 text-amber-300 bg-amber-500/10' : 'border-slate-700 text-slate-400'}`}
        >
          <Repeat className="w-4 h-4" />
        </button>
      </div>

      {replaying && replay && (
        <div className="bg-slate-950/70 border border-slate-800 rounded-lg p-2.5 space-y-1.5">
          <div className="flex items-center justify-between gap-2 text-xs">
            <span className="text-slate-300 font-mono truncate">{replay.current || 'finishing'}</span>
            <span className="text-slate-500 shrink-0">
              file {Math.min(replay.index + 1, replay.files.length)} / {replay.files.length}
              {replay.loops ? ` · loop ${replay.loops + 1}` : ''}
            </span>
          </div>
          <div className="h-1.5 bg-slate-800 rounded-full overflow-hidden">
            <div
              className="h-full bg-amber-400 transition-[width] duration-200"
              style={{ width: `${((replay.index + replay.file_progress) / replay.files.length) * 100}%` }}
            />
          </div>
          <div className="flex items-center justify-between gap-2">
            <span className="text-[11px] text-slate-400">
              Logger clock <span className="font-mono text-amber-300">{replay.recorded_time || '—'}</span>
            </span>
            {replay.files.length > 1 && (
              <select
                className="bg-slate-950 border border-slate-700 rounded text-[11px] text-slate-300 px-1 py-0.5 max-w-[50%]"
                value={replay.index}
                onChange={(e) => api.seek(Number(e.target.value))}
              >
                {replay.files.map((f, i) => (
                  <option key={f.id} value={i}>
                    {i + 1}. {f.name}
                  </option>
                ))}
              </select>
            )}
          </div>
        </div>
      )}

      {/* Library */}
      <div className="flex items-center gap-2">
        <div className="relative flex-1">
          <Search className="w-3.5 h-3.5 text-slate-500 absolute left-2.5 top-1/2 -translate-y-1/2" />
          <input
            className={`${inputCls} !pl-8`}
            placeholder="Filter: 2026-08-04_14, blast…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <button type="button" title="Reload the file list" onClick={load} className="p-2 rounded-lg border border-slate-700 text-slate-400 hover:text-slate-200">
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
        </button>
        <button
          type="button"
          title="Add CSV files from this computer"
          onClick={() => fileInput.current?.click()}
          className="flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-700 text-slate-300 text-sm hover:bg-slate-800"
        >
          <Upload className="w-4 h-4" /> Add
        </button>
        <input ref={fileInput} type="file" accept=".csv" multiple className="hidden" onChange={(e) => { upload(e.target.files); e.target.value = ''; }} />
      </div>

      {lib?.geophone_error && <p className="text-[11px] text-amber-300">{lib.geophone_error}</p>}

      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-400">
        {mixed && <Segmented value={source} options={SOURCES} onChange={setSource} />}
        <label className="flex items-center gap-1.5 cursor-pointer">
          <input type="checkbox" checked={onlyEvents} onChange={(e) => setOnlyEvents(e.target.checked)} className="accent-amber-400" />
          Only files with logged events
        </label>
        <button type="button" onClick={() => setShowKnown((s) => !s)} className="flex items-center gap-1 text-amber-300 hover:text-amber-200">
          <BookMarked className="w-3.5 h-3.5" /> Field-log events
        </button>
        <span className="ml-auto">
          {selected.size} selected
          {selected.size > 0 && (
            <button type="button" onClick={() => setSelected(new Set())} className="ml-1.5 text-slate-500 hover:text-slate-300 inline-flex align-middle">
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </span>
      </div>

      {showKnown && lib && (
        <div className="border border-slate-800 rounded-lg divide-y divide-slate-800 max-h-48 overflow-y-auto custom-scrollbar">
          {lib.known_events.map((ev, i) => (
            <button
              key={i}
              type="button"
              onClick={() => pickKnown(ev)}
              className="w-full text-left px-2.5 py-1.5 hover:bg-slate-800/60 flex items-start gap-2"
            >
              <span className="w-2 h-2 rounded-full mt-1.5 shrink-0" style={{ background: eventColor(ev.type) }} />
              <span className="min-w-0">
                <span className="text-xs text-slate-200">{EVENT_NAMES[ev.type] || ev.label}</span>
                <span className="text-[11px] text-slate-500 font-mono ml-2">
                  {ev.start.slice(5, 10)} {hhmmss(ev.start)}–{hhmmss(ev.end)}
                </span>
                {ev.note && <span className="block text-[11px] text-slate-500 truncate">{ev.note}</span>}
              </span>
            </button>
          ))}
        </div>
      )}

      <div className="flex-1 min-h-[180px] overflow-y-auto custom-scrollbar border border-slate-800 rounded-lg">
        {!lib ? (
          <div className="p-4 text-sm text-slate-500">Loading recordings…</div>
        ) : !lib.total_files ? (
          <div className="p-4 text-sm text-slate-500 space-y-1">
            <p>No recordings yet. Drop CSV files here or use Add; recordings imported into GeoPhone appear here too.</p>
            {lib.data_dir_setting && !lib.data_dir && (
              <p className="text-[11px]">
                The field-data folder <span className="font-mono">{lib.data_dir_setting}</span> was not found; set GEOSENSOR_DATA_DIR in .env.
              </p>
            )}
          </div>
        ) : !days.length ? (
          <div className="p-4 text-sm text-slate-500">Nothing matches that filter.</div>
        ) : (
          days.map((d) => {
            const isOpen = open.has(d.day) || !!query;
            const nSel = d.files.filter((f) => selected.has(f.id)).length;
            const nEv = d.files.filter((f) => f.events.length).length;
            return (
              <div key={d.day} className="border-b border-slate-800 last:border-b-0">
                <div className="flex items-center gap-2 px-2 py-1.5 bg-slate-950/60 sticky top-0 z-10">
                  <input
                    type="checkbox"
                    className="accent-amber-400"
                    checked={nSel === d.files.length}
                    ref={(el) => {
                      if (el) el.indeterminate = nSel > 0 && nSel < d.files.length;
                    }}
                    onChange={() => toggleDay(d)}
                  />
                  <button
                    type="button"
                    onClick={() =>
                      setOpen((prev) => {
                        const next = new Set(prev);
                        if (next.has(d.day)) next.delete(d.day);
                        else next.add(d.day);
                        return next;
                      })
                    }
                    className="flex items-center gap-1 flex-1 text-left min-w-0"
                  >
                    {isOpen ? <ChevronDown className="w-3.5 h-3.5 text-slate-500" /> : <ChevronRight className="w-3.5 h-3.5 text-slate-500" />}
                    <FolderOpen className="w-3.5 h-3.5 text-amber-400/80" />
                    <span className="text-sm text-slate-200 font-mono">{d.day}</span>
                    <span className="text-[11px] text-slate-500 ml-1">
                      {d.files.length} files{nEv ? ` · ${nEv} with events` : ''}{nSel ? ` · ${nSel} selected` : ''}
                    </span>
                  </button>
                </div>
                {isOpen &&
                  d.files.map((f) => (
                    <div
                      key={f.id}
                      onClick={(e) => toggleFile(f.id, e.shiftKey)}
                      className={`flex items-center gap-2 pl-7 pr-2 py-1 cursor-pointer select-none text-xs hover:bg-slate-800/50 ${
                        selected.has(f.id) ? 'bg-amber-500/10' : ''
                      } ${replay?.current === f.name ? 'outline outline-1 outline-amber-400/60' : ''}`}
                    >
                      <input type="checkbox" readOnly checked={selected.has(f.id)} className="accent-amber-400 pointer-events-none" />
                      <span className="font-mono text-slate-300 shrink-0">
                        {f.start ? `${hhmmss(f.start)}–${hhmmss(f.end)}` : f.name}
                      </span>
                      <span className="flex gap-1 min-w-0 overflow-hidden">
                        {f.events.map((e) => (
                          <span key={e} className="px-1.5 rounded text-[10px] font-semibold text-slate-900 shrink-0" style={{ background: eventColor(e) }}>
                            {EVENT_NAMES[e] || e}
                          </span>
                        ))}
                      </span>
                      <span className="ml-auto text-[10px] text-slate-500 shrink-0">
                        {f.source === 'geophone' ? (
                          <>
                            GeoPhone · {f.station} · {((f.samples || 0) / 1000).toFixed(1)}k samples
                          </>
                        ) : (
                          <>
                            {f.source === 'upload' ? 'uploaded · ' : ''}
                            {(f.size / 1024).toFixed(0)} KB
                          </>
                        )}
                      </span>
                      {f.source === 'upload' && (
                        <button
                          type="button"
                          title="Remove this upload"
                          onClick={(e) => {
                            e.stopPropagation();
                            removeUpload(f.id);
                          }}
                          className="text-slate-500 hover:text-red-400"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}
                    </div>
                  ))}
              </div>
            );
          })
        )}
      </div>
      <p className="text-[11px] text-slate-500">
        Shift-click selects a range. Files play back to back on the logger&apos;s own timing; gaps between files on different days are closed up.
      </p>
    </div>
  );
}
