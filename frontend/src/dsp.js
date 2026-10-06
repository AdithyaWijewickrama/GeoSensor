/** Small signal helpers for the scope and spectrogram. */

export const EVENT_COLORS = {
  natural_rockfall: '#f59e0b',
  block_fall: '#ef4444',
  blast: '#f43f5e',
  residual_scaling: '#a78bfa',
  crew_activity: '#38bdf8',
  footsteps: '#34d399',
  train_passage: '#e879f9',
};

export const EVENT_NAMES = {
  natural_rockfall: 'Rockfall',
  block_fall: 'Block fall',
  blast: 'Blast',
  residual_scaling: 'Scaling',
  crew_activity: 'Crew at sensor',
  footsteps: 'Footsteps',
  train_passage: 'Train passage',
};

export const eventName = (type, fallback) => EVENT_NAMES[type] || fallback || type;

export const eventColor = (type) => EVENT_COLORS[type] || '#94a3b8';

/** Index of the first element of sorted `arr` that is >= x. */
export function lowerBound(arr, x) {
  let lo = 0;
  let hi = arr.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] < x) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}

/** In-place iterative radix-2 FFT. re/im are Float64Arrays of a power-of-two length. */
export function fft(re, im) {
  const n = re.length;
  for (let i = 1, j = 0; i < n; i++) {
    let bit = n >> 1;
    for (; j & bit; bit >>= 1) j ^= bit;
    j ^= bit;
    if (i < j) {
      [re[i], re[j]] = [re[j], re[i]];
      [im[i], im[j]] = [im[j], im[i]];
    }
  }
  for (let len = 2; len <= n; len <<= 1) {
    const ang = (-2 * Math.PI) / len;
    const wr = Math.cos(ang);
    const wi = Math.sin(ang);
    for (let i = 0; i < n; i += len) {
      let cr = 1;
      let ci = 0;
      for (let k = 0; k < len / 2; k++) {
        const a = i + k;
        const b = a + len / 2;
        const tr = re[b] * cr - im[b] * ci;
        const ti = re[b] * ci + im[b] * cr;
        re[b] = re[a] - tr;
        im[b] = im[a] - ti;
        re[a] += tr;
        im[a] += ti;
        const ncr = cr * wr - ci * wi;
        ci = cr * wi + ci * wr;
        cr = ncr;
      }
    }
  }
}

/**
 * Resamples the irregular logger stream onto a uniform grid (linear interpolation),
 * which the FFT needs. Returns a Float64Array covering [t0, t1).
 */
export function resampleUniform(t, v, t0, t1, fs) {
  const n = Math.max(0, Math.floor(((t1 - t0) * fs) / 1000));
  const out = new Float64Array(n);
  let j = Math.max(0, lowerBound(t, t0) - 1);
  for (let i = 0; i < n; i++) {
    const ti = t0 + (i * 1000) / fs;
    while (j < t.length - 2 && t[j + 1] < ti) j++;
    if (t.length < 2 || ti <= t[0]) out[i] = t.length ? v[0] : 0;
    else if (ti >= t[t.length - 1]) out[i] = v[v.length - 1];
    else {
      const span = t[j + 1] - t[j] || 1;
      out[i] = v[j] + ((v[j + 1] - v[j]) * (ti - t[j])) / span;
    }
  }
  return out;
}

const HANN = new Map();
function hann(n) {
  if (!HANN.has(n)) {
    const w = new Float64Array(n);
    for (let i = 0; i < n; i++) w[i] = 0.5 - 0.5 * Math.cos((2 * Math.PI * i) / (n - 1));
    HANN.set(n, w);
  }
  return HANN.get(n);
}

/** Power spectrum in dB (one-sided, n/2 bins) of one Hann-windowed frame. */
export function powerDb(frame) {
  const n = frame.length;
  const w = hann(n);
  const re = new Float64Array(n);
  const im = new Float64Array(n);
  let mean = 0;
  for (let i = 0; i < n; i++) mean += frame[i];
  mean /= n;
  for (let i = 0; i < n; i++) re[i] = (frame[i] - mean) * w[i];
  fft(re, im);
  const out = new Float64Array(n / 2);
  for (let k = 0; k < n / 2; k++) out[k] = 10 * Math.log10((re[k] * re[k] + im[k] * im[k]) / n + 1e-20);
  return out;
}

/** Perceptual dark-to-bright colour ramp (approximates "inferno"), x in [0, 1]. */
const STOPS = [
  [0, 0, 4], [31, 12, 72], [85, 15, 109], [136, 34, 106], [186, 54, 85],
  [227, 89, 51], [249, 140, 10], [249, 201, 50], [252, 255, 164],
];
export function heat(x) {
  const c = Math.min(1, Math.max(0, x)) * (STOPS.length - 1);
  const i = Math.min(STOPS.length - 2, Math.floor(c));
  const f = c - i;
  const a = STOPS[i];
  const b = STOPS[i + 1];
  return [a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f, a[2] + (b[2] - a[2]) * f];
}

export function formatMv(mv) {
  const a = Math.abs(mv);
  if (a === 0) return '0';
  if (a < 1) return `${(mv * 1000).toFixed(a < 0.01 ? 1 : 0)} µV`;
  if (a < 10) return `${mv.toFixed(2)} mV`;
  return `${mv.toFixed(1)} mV`;
}
