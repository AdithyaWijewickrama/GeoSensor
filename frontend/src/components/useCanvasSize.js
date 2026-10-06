import { useEffect, useRef, useState } from 'react';

/** Keeps a canvas sized to its container at device-pixel resolution; returns [ref, size]. */
export function useCanvasSize() {
  const ref = useRef(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const ro = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      setSize({ w: Math.floor(width), h: Math.floor(height) });
    });
    ro.observe(el.parentElement);
    return () => ro.disconnect();
  }, []);
  return [ref, size];
}
