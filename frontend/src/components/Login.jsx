import { useEffect, useRef, useState } from 'react';
import { Activity, ExternalLink, ShieldCheck } from 'lucide-react';
import { api } from '../api';

const GSI_SRC = 'https://accounts.google.com/gsi/client';

function loadGsi() {
  if (window.google?.accounts?.id) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const existing = document.querySelector(`script[src="${GSI_SRC}"]`);
    const script = existing || document.createElement('script');
    script.addEventListener('load', () => resolve());
    script.addEventListener('error', () => reject(new Error('Google sign-in could not load')));
    if (!existing) {
      script.src = GSI_SRC;
      script.async = true;
      document.head.appendChild(script);
    }
  });
}

const inFrame = (() => {
  try {
    return window.self !== window.top;
  } catch {
    return true;
  }
})();

/**
 * Sign-in screen: Google, checked by GeoPhone. Only people GeoPhone grants
 * access to get past it.
 */
export default function Login({ clientId, onSignedIn }) {
  const button = useRef(null);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!clientId) return;
    let cancelled = false;
    loadGsi()
      .then(() => {
        if (cancelled || !button.current) return;
        window.google.accounts.id.initialize({
          client_id: clientId,
          callback: async ({ credential }) => {
            setBusy(true);
            setError(null);
            try {
              const { user } = await api.signIn(credential);
              onSignedIn(user);
            } catch (err) {
              setError(err.message);
            } finally {
              setBusy(false);
            }
          },
        });
        window.google.accounts.id.renderButton(button.current, { theme: 'filled_black', size: 'large', shape: 'pill', text: 'signin_with' });
      })
      .catch((err) => !cancelled && setError(err.message));
    return () => {
      cancelled = true;
    };
  }, [clientId, onSignedIn]);

  return (
    <div className="min-h-screen bg-slate-950 text-slate-300 flex items-center justify-center p-4">
      <div className="w-full max-w-sm bg-slate-900/80 border border-slate-800 rounded-2xl p-6 space-y-5 shadow-2xl">
        <div className="flex items-center gap-3">
          <div className="p-2 bg-sky-500/10 rounded-lg border border-sky-500/20">
            <Activity className="w-6 h-6 text-sky-400" />
          </div>
          <div>
            <h1 className="text-xl font-bold text-slate-100">GeoSensor</h1>
            <p className="text-xs text-slate-500">Geophone digital twin</p>
          </div>
        </div>
        <p className="text-sm text-slate-400">
          Sign in with the Google account you use for GeoPhone. Only GeoPhone users can drive or watch the sensors.
        </p>
        {clientId ? (
          <div className="flex justify-center min-h-[44px]">
            <div ref={button} className={busy ? 'opacity-50 pointer-events-none' : ''} />
          </div>
        ) : (
          <p className="text-sm text-red-300">GOOGLE_CLIENT_ID is not set on the server, so sign-in can&apos;t start.</p>
        )}
        {busy && <p className="text-xs text-slate-400 text-center">Checking with GeoPhone…</p>}
        {error && <p className="text-sm text-red-300 bg-red-500/10 border border-red-500/30 rounded-lg px-3 py-2">{error}</p>}
        {inFrame && (
          <a
            href={window.location.href}
            target="_blank"
            rel="noreferrer"
            className="flex items-center justify-center gap-1.5 text-xs text-sky-300 hover:text-sky-200"
          >
            <ExternalLink className="w-3.5 h-3.5" /> Sign-in blocked here? Open GeoSensor in its own tab
          </a>
        )}
        <p className="flex items-center gap-1.5 text-[11px] text-slate-500">
          <ShieldCheck className="w-3.5 h-3.5" /> GeoPhone checks your access; GeoSensor keeps no passwords.
        </p>
      </div>
    </div>
  );
}
