import { useEffect } from 'react';
import { eventColor, eventName, lowerBound } from '../dsp';
import { useCanvasSize } from './useCanvasSize';

function niceStep(range, target) {
  const raw = range / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const n = raw / mag;
  return (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * mag;
}

function fmtTick(value, units) {
  if (units === 'counts') return value.toFixed(0);
  const a = Math.abs(value);
  if (a === 0) return '0';
  if (a < 0.01) return `${(value * 1000).toFixed(1)}µ`;
  if (a < 1) return `${(value * 1000).toFixed(0)}µ`;
  return a < 10 ? value.toFixed(1) : value.toFixed(0);
}

/**
 * The oscilloscope: the last `windowS` seconds of the stream, drawn as a
 * min/max envelope per pixel column so every spike survives at any zoom.
 * Injected events are shaded bands, trigger detections are markers on top.
 */
export default function Scope({ buffer, frame, windowS, scale, units, threshold, events, device }) {
  const [ref, size] = useCanvasSize();

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas || !size.w || !size.h) return;
    const dpr = window.devicePixelRatio || 1;
    canvas.width = size.w * dpr;
    canvas.height = size.h * dpr;
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    const W = size.w;
    const H = size.h;
    const left = 52;
    const right = 10;
    const top = 18;
    const bottom = 22;
    const pw = W - left - right;
    const ph = H - top - bottom;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = '#020617';
    ctx.fillRect(0, 0, W, H);

    const { t, v } = buffer.current;
    const lsbMv = device ? device.lsb_uv / 1000 : 0.0078127;
    const fullMv = device ? device.range_mv : 256;
    const k = units === 'counts' ? 1 / lsbMv : 1;
    const tEnd = t.length ? t[t.length - 1] : Date.now();
    const tStart = tEnd - windowS * 1000;
    const i0 = Math.max(0, lowerBound(t, tStart) - 1);

    // Vertical range.
    let yMax;
    if (scale === 'auto') {
      let m = 0;
      for (let i = i0; i < t.length; i++) m = Math.max(m, Math.abs(v[i]));
      yMax = Math.max(m * 1.15, lsbMv * 4);
    } else {
      yMax = Number(scale);
    }
    yMax *= k;
    const y = (val) => top + ph / 2 - (val / yMax) * (ph / 2);
    const x = (tm) => left + ((tm - tStart) / (windowS * 1000)) * pw;

    // Grid and labels.
    ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    const ys = niceStep(2 * yMax, 6);
    for (let val = -Math.floor(yMax / ys) * ys; val <= yMax + 1e-12; val += ys) {
      const yy = y(val);
      ctx.strokeStyle = Math.abs(val) < ys / 2 ? 'rgba(148,163,184,0.25)' : 'rgba(148,163,184,0.08)';
      ctx.beginPath();
      ctx.moveTo(left, yy);
      ctx.lineTo(W - right, yy);
      ctx.stroke();
      ctx.fillStyle = '#64748b';
      ctx.fillText(fmtTick(val, units), left - 6, yy);
    }
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    const xs = niceStep(windowS, 8);
    for (let s = 0; s <= windowS + 1e-9; s += xs) {
      const xx = x(tEnd - s * 1000);
      ctx.strokeStyle = 'rgba(148,163,184,0.08)';
      ctx.beginPath();
      ctx.moveTo(xx, top);
      ctx.lineTo(xx, top + ph);
      ctx.stroke();
      ctx.fillStyle = '#64748b';
      ctx.fillText(s === 0 ? 'now' : `-${s}s`, xx, top + ph + 6);
    }
    ctx.save();
    ctx.translate(12, top + ph / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.fillText(units === 'counts' ? 'ADC counts' : 'mV', 0, 0);
    ctx.restore();

    ctx.save();
    ctx.beginPath();
    ctx.rect(left, top, pw, ph);
    ctx.clip();

    // Injected events: shaded bands.
    for (const ev of events) {
      if (ev.kind !== 'injected' || ev.end_ms < tStart || ev.start_ms > tEnd) continue;
      const x0 = Math.max(left, x(ev.start_ms));
      const x1 = Math.min(W - right, x(ev.end_ms));
      const c = eventColor(ev.type);
      ctx.fillStyle = `${c}1f`;
      ctx.fillRect(x0, top, Math.max(1, x1 - x0), ph);
      ctx.fillStyle = c;
      ctx.fillRect(x(ev.start_ms), top, 2, ph);
      ctx.font = '600 10px ui-sans-serif, system-ui, sans-serif';
      ctx.textAlign = 'left';
      ctx.fillText(eventName(ev.type, ev.label), x(ev.start_ms) + 5, top + 4);
    }

    // Full-scale and trigger lines.
    const full = fullMv * k;
    if (full <= yMax) {
      ctx.strokeStyle = 'rgba(239,68,68,0.6)';
      ctx.setLineDash([2, 3]);
      for (const s of [1, -1]) {
        ctx.beginPath();
        ctx.moveTo(left, y(s * full));
        ctx.lineTo(W - right, y(s * full));
        ctx.stroke();
      }
    }
    const thr = threshold * k;
    if (thr > 0 && thr <= yMax) {
      ctx.strokeStyle = 'rgba(250,204,21,0.45)';
      ctx.setLineDash([6, 4]);
      for (const s of [1, -1]) {
        ctx.beginPath();
        ctx.moveTo(left, y(s * thr));
        ctx.lineTo(W - right, y(s * thr));
        ctx.stroke();
      }
    }
    ctx.setLineDash([]);

    // Waveform envelope.
    if (t.length > 1) {
      ctx.strokeStyle = '#38bdf8';
      ctx.lineWidth = 1;
      ctx.beginPath();
      const colMs = (windowS * 1000) / pw;
      let i = i0;
      let started = false;
      for (let px = 0; px < pw && i < t.length; px++) {
        const colEnd = tStart + (px + 1) * colMs;
        let lo = Infinity;
        let hi = -Infinity;
        while (i < t.length && t[i] < colEnd) {
          const val = v[i] * k;
          if (val < lo) lo = val;
          if (val > hi) hi = val;
          i++;
        }
        if (lo === Infinity) continue;
        const xx = left + px + 0.5;
        if (!started) {
          ctx.moveTo(xx, y(hi));
          started = true;
        } else {
          ctx.lineTo(xx, y(hi));
        }
        if (lo !== hi) ctx.lineTo(xx, y(lo));
      }
      ctx.stroke();
    }

    // Detections: markers along the top edge.
    for (const ev of events) {
      if (ev.kind !== 'detected' || ev.start_ms == null || ev.start_ms > tEnd || ev.end_ms < tStart) continue;
      const xx = x(ev.start_ms);
      const yy = top + ph - 8;
      ctx.fillStyle = ev.source === 'server' ? '#f472b6' : '#facc15';
      ctx.beginPath();
      if (ev.source === 'server') {
        ctx.moveTo(xx, yy - 6);
        ctx.lineTo(xx + 5, yy);
        ctx.lineTo(xx, yy + 6);
        ctx.lineTo(xx - 5, yy);
      } else {
        ctx.moveTo(xx - 5, yy + 5);
        ctx.lineTo(xx + 5, yy + 5);
        ctx.lineTo(xx, yy - 4);
      }
      ctx.fill();
      if (ev.end_ms > ev.start_ms) {
        ctx.fillRect(xx, yy + 7, Math.max(1, x(ev.end_ms) - xx), 2);
      }
    }
    ctx.restore();

    if (!t.length) {
      ctx.fillStyle = '#475569';
      ctx.font = '13px ui-sans-serif, system-ui, sans-serif';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText('No signal. Start the live sensor or a replay.', left + pw / 2, top + ph / 2);
    }
  }, [ref, size, frame, windowS, scale, units, threshold, events, device, buffer]);

  return <canvas ref={ref} style={{ width: size.w, height: size.h, display: 'block' }} />;
}
