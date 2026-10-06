import { useEffect, useRef, useState } from 'react';
import { api } from './api';

const POLL_MS = 200;
const KEEP_MS = 125_000; // sample time kept client-side (the scope shows up to 120 s)

/**
 * Polls one sensor (by slot) and keeps a rolling copy of its stream.
 *
 * Samples live in a ref (they change five times a second and would be costly
 * as React state); `frame` bumps whenever new samples arrive so canvases redraw.
 */
export function useTwin(slot) {
  const [state, setState] = useState(null);
  const [events, setEvents] = useState([]);
  const [logs, setLogs] = useState([]);
  const [online, setOnline] = useState(true);
  const [frame, setFrame] = useState(0);
  const buf = useRef({ t: [], v: [] });
  const cursors = useRef({ seq: null, events: 0, logs: 0 });

  useEffect(() => {
    // A different sensor: start from scratch.
    buf.current = { t: [], v: [] };
    cursors.current = { seq: null, events: 0, logs: 0 };
    setState(null);
    setEvents([]);
    setLogs([]);
    setFrame((f) => f + 1);
    if (!slot) return undefined;
    api.useSensor(slot);
    let alive = true;
    let timer;

    const tick = async () => {
      try {
        const c = cursors.current;
        const s = await api.state(c.seq, c.events, c.logs);
        if (!alive) return;
        setOnline(true);
        const b = buf.current;
        if (s.reset) {
          b.t = s.samples.t.slice();
          b.v = s.samples.v.slice();
        } else if (s.samples.t.length) {
          b.t = b.t.concat(s.samples.t);
          b.v = b.v.concat(s.samples.v);
        }
        // The server restarted: its counters went back to zero.
        if (s.event_seq < c.events) setEvents([]);
        if (s.log_seq < c.logs) setLogs([]);
        if (b.t.length) {
          const cutoff = b.t[b.t.length - 1] - KEEP_MS;
          let i = 0;
          while (i < b.t.length && b.t[i] < cutoff) i++;
          if (i > 0) {
            b.t.splice(0, i);
            b.v.splice(0, i);
          }
        }
        if (s.reset || s.samples.t.length) setFrame((f) => f + 1);
        if (s.events.length) setEvents((prev) => [...prev, ...s.events].slice(-300));
        if (s.logs.length) setLogs((prev) => [...prev, ...s.logs].slice(-300));
        c.seq = s.seq;
        c.events = s.event_seq;
        c.logs = s.log_seq;
        setState(s);
      } catch (err) {
        // Only a network failure means the backend is down; 4xx answers come from a live server.
        if (alive) setOnline(err?.status !== undefined);
      }
      if (alive) timer = setTimeout(tick, POLL_MS);
    };
    tick();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [slot]);

  const clearLogs = () => setLogs([]);
  return { state, events, logs, online, frame, buffer: buf, clearLogs };
}
