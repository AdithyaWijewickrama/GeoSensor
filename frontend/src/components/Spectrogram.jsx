import { useEffect, useRef } from 'react';
import { heat, lowerBound, powerDb, resampleUniform } from '../dsp';
import { useCanvasSize } from './useCanvasSize';

const NFFT = 256;
const HOP = 48;
const DB_RANGE = 60;

/**
 * Spectrogram of the scope window (time across, 0 to Nyquist up the side) next
 * to the spectrum of the newest ~1.3 s, so an event's frequency signature is
 * visible: rockfall around 15-25 Hz, scaling bars at 60-80 Hz, broadband blasts.
 */
export default function Spectrogram({ buffer, frame, windowS, fs, onPeak }) {
  const [ref, size] = useCanvasSize();
  const peakRef = useRef(null);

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
    const specW = Math.min(170, Math.floor(W * 0.22));
    const gap = 26;
    const right = 10;
    const top = 8;
    const bottom = 20;
    const gw = W - left - right - specW - gap;
    const ph = H - top - bottom;
    ctx.fillStyle = '#020617';
    ctx.fillRect(0, 0, W, H);

    const { t, v } = buffer.current;
    const nyq = fs / 2;
    ctx.font = '10px ui-monospace, SFMono-Regular, Menlo, monospace';
    ctx.fillStyle = '#64748b';
    ctx.textAlign = 'right';
    ctx.textBaseline = 'middle';
    for (let f = 0; f <= nyq; f += 20) {
      const yy = top + ph - (f / nyq) * ph;
      ctx.fillText(`${f}`, left - 6, yy);
    }
    ctx.save();
    ctx.translate(12, top + ph / 2);
    ctx.rotate(-Math.PI / 2);
    ctx.textAlign = 'center';
    ctx.fillText('Hz', 0, 0);
    ctx.restore();

    if (t.length < NFFT || gw < 20) {
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(left, top, gw, ph);
      return;
    }
    const tEnd = t[t.length - 1];
    const tStart = tEnd - windowS * 1000;
    const from = Math.max(t[lowerBound(t, tStart)], tStart) - (NFFT * 1000) / fs;
    const u = resampleUniform(t, v, from, tEnd, fs);
    const cols = [];
    for (let s = 0; s + NFFT <= u.length; s += HOP) cols.push({ end: from + ((s + NFFT) * 1000) / fs, db: powerDb(u.subarray(s, s + NFFT)) });
    if (!cols.length) return;

    // Colour scale: the loudest bin sets the top, DB_RANGE below it is black.
    let top_db = -Infinity;
    for (const c of cols) for (let k = 1; k < c.db.length; k++) top_db = Math.max(top_db, c.db[k]);
    const floor = top_db - DB_RANGE;

    const bins = NFFT / 2;
    const img = ctx.createImageData(Math.max(1, Math.floor(gw * dpr)), Math.max(1, Math.floor(ph * dpr)));
    const iw = img.width;
    const ih = img.height;
    const msPerPx = (windowS * 1000) / iw;
    let ci = 0;
    for (let px = 0; px < iw; px++) {
      const tm = tStart + (px + 0.5) * msPerPx;
      while (ci < cols.length - 1 && cols[ci].end < tm) ci++;
      const col = cols[ci];
      const has = col.end >= tm - (HOP * 1000) / fs && col.end - (NFFT * 1000) / fs <= tm + (NFFT * 1000) / fs;
      for (let py = 0; py < ih; py++) {
        const k = Math.min(bins - 1, Math.floor(((ih - 1 - py) / ih) * bins));
        const o = (py * iw + px) * 4;
        if (!has) {
          img.data[o] = 15; img.data[o + 1] = 23; img.data[o + 2] = 42; img.data[o + 3] = 255;
          continue;
        }
        const [r, g, b] = heat((col.db[k] - floor) / DB_RANGE);
        img.data[o] = r; img.data[o + 1] = g; img.data[o + 2] = b; img.data[o + 3] = 255;
      }
    }
    ctx.putImageData(img, Math.round(left * dpr), Math.round(top * dpr));

    // Time labels.
    ctx.fillStyle = '#64748b';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    ctx.fillText(`-${windowS}s`, left + 14, top + ph + 5);
    ctx.fillText('now', left + gw - 10, top + ph + 5);

    // Spectrum of the newest frame.
    const last = cols[cols.length - 1].db;
    const sx = left + gw + gap;
    ctx.strokeStyle = 'rgba(148,163,184,0.15)';
    ctx.strokeRect(sx, top, specW, ph);
    ctx.beginPath();
    ctx.strokeStyle = '#fbbf24';
    let peakK = 1;
    for (let k = 1; k < bins; k++) {
      if (last[k] > last[peakK]) peakK = k;
      const xx = sx + Math.max(0, Math.min(1, (last[k] - floor) / DB_RANGE)) * specW;
      const yy = top + ph - (k / bins) * ph;
      if (k === 1) ctx.moveTo(xx, yy);
      else ctx.lineTo(xx, yy);
    }
    ctx.stroke();
    const peakHz = (peakK * fs) / NFFT;
    ctx.fillStyle = '#fbbf24';
    ctx.textAlign = 'center';
    ctx.fillText(`peak ${peakHz.toFixed(1)} Hz`, sx + specW / 2, top + ph + 5);
    if (onPeak && peakRef.current !== peakK) {
      peakRef.current = peakK;
      onPeak(peakHz);
    }
  }, [ref, size, frame, windowS, fs, buffer, onPeak]);

  return <canvas ref={ref} style={{ width: size.w, height: size.h, display: 'block' }} />;
}
