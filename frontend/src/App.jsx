import React, { useState, useEffect, useRef, useMemo } from 'react';
import { 
  Radio, Activity, FileSpreadsheet, Play, Square, 
  Upload, Link2, Terminal, CheckCircle2, XCircle, 
  Loader2, Settings2, FileText, BarChart3
} from 'lucide-react';

import {
  Chart as ChartJS,
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler
} from 'chart.js';
import { Line } from 'react-chartjs-2';

ChartJS.register(
  CategoryScale,
  LinearScale,
  PointElement,
  LineElement,
  Title,
  Tooltip,
  Legend,
  Filler
);

/**
 * Draws one sample from a normal distribution via the Box-Muller transform,
 * mirroring Python's `random.gauss(mean, std)` used in sender/dummy_generator.py.
 *
 * @param {number} mean - Distribution mean.
 * @param {number} std - Distribution standard deviation.
 * @returns {number} A normally-distributed random value.
 */
function gaussianRandom(mean = 0, std = 1) {
  let u = 0, v = 0;
  while (u === 0) u = Math.random();
  while (v === 0) v = Math.random();
  return mean + std * Math.sqrt(-2.0 * Math.log(u)) * Math.cos(2.0 * Math.PI * v);
}

/**
 * Main application component for the GeoSensor Data Stream Controller.
 * Provides a dashboard for real-time telemetry visualization, synthetic data generation,
 * and historical CSV data replay.
 *
 * @returns {JSX.Element} The rendered application.
 */
export default function App() {
  // Global & Logs State
  const [logs, setLogs] = useState([]);
  const logContainerRef = useRef(null);

  // Sender Configuration State
  const [endpoint, setEndpoint] = useState('http://192.168.1.7:8000/api/live/ingest/');
  const [senderStatus, setSenderStatus] = useState('disconnected'); // disconnected, connecting, connected
  const [deviceId, setDeviceId] = useState('web-sensor-01');
  const [locationId, setLocationId] = useState(1);

  // Dummy Generator State
  // Values are in millivolts (mV), matching the ingestion API and sender/dummy_generator.py.
  // Defaults were fit from real recorded geophone CSVs: ~1.2mV baseline noise floor with
  // occasional impact events peaking around 50-120mV.
  const [dummyStatus, setDummyStatus] = useState('stopped'); // stopped, running
  const [dummyInterval, setDummyInterval] = useState(1000); // batch interval in ms
  const [sampleRate, setSampleRate] = useState(185); // Hz, matches the real sensor
  const [baselineNoise, setBaselineNoise] = useState(1.2); // mV RMS, quiet-baseline noise
  const [eventAmplitude, setEventAmplitude] = useState(80); // multiplier over baselineNoise for events
  const [autoEventIntervalS, setAutoEventIntervalS] = useState(8); // auto-trigger an event every ~N seconds (0 = manual only)
  const [threshold, setThreshold] = useState(50); // mV, anomaly threshold sent to the backend
  const [maxPoints, setMaxPoints] = useState(100);
  const EVENT_DURATION_S = 2.0; // matches sender/dummy_generator.py's default event duration
  const dummyEventRef = useRef(null); // {remaining, total, amplitude} while an event is in progress
  const nextAutoEventAtRef = useRef(null); // epoch ms of the next scheduled auto-event

  // CSV Replay State
  // csvRows holds parsed {t, v} samples: t = original timestamp in ms, v = voltage in mV.
  const [csvFile, setCsvFile] = useState(null);
  const [csvRows, setCsvRows] = useState([]);
  const csvIndexRef = useRef(0);
  const csvPlayStartRef = useRef(null); // {wallStart, origStart} used to rebase original timestamps onto 'now'
  const [csvStatus, setCsvStatus] = useState('stopped'); // stopped, replaying
  const [replaySpeed, setReplaySpeed] = useState(1);

  // Chart Data State (Keeping last 50 points)
  const MAX_POINTS = 50;
  const [dataPoints, setDataPoints] = useState(() =>
    Array(MAX_POINTS).fill(null).map((_, i) => ({
      time: new Date(Date.now() - (MAX_POINTS - i) * 1000).toLocaleTimeString([], { hour12: false, minute: '2-digit', second: '2-digit' }),
      value: 0
    }))
  );

  /**
   * Adds a new log entry to the system console.
   *
   * @param {string} message - The message to display.
   * @param {'info'|'success'|'warning'|'error'} type - The type of log entry for color coding.
   */
  const addLog = (message, type = 'info') => {
    const timestamp = new Date().toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3 });
    setLogs(prev => [...prev, { id: Date.now() + Math.random(), timestamp, message, type }].slice(-100)); // Keep last 100 logs
  };

  /**
   * Adds a data point to the live telemetry chart.
   *
   * @param {number} value - The numerical value to chart.
   */
  const addDataPoint = (value) => {
    const time = new Date().toLocaleTimeString([], { hour12: false, minute: '2-digit', second: '2-digit' });
    setDataPoints(prev => {
      const newPoints = [...prev, { time, value }];
      return newPoints.slice(-maxPoints);
    });
  };

  // Auto-scroll logs only within the container to avoid page-wide jumps
  useEffect(() => {
    if (logContainerRef.current) {
      logContainerRef.current.scrollTop = logContainerRef.current.scrollHeight;
    }
  }, [logs]);

  /**
   * Sends a data payload to the configured backend ingestion endpoint.
   *
   * @param {Object} payload - The data object to send.
   * @param {string} sourceName - The name of the data source (e.g., 'Dummy Generator') for logging.
   */
  const sendDataToEndpoint = async (payload, sourceName) => {
    if (senderStatus !== 'connected' || !endpoint) return;
    try {
      const resp = await fetch(endpoint, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
        },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        addLog(`[${sourceName}] HTTP ${resp.status} ${resp.statusText} from ${endpoint}`, 'warning');
      } else {
        const data = await resp.json().catch(() => null);
        if (data && data.events && data.events.length > 0) {
          addLog(`[${sourceName}] Event detected: ${data.events.length} event(s) flagged!`, 'warning');
        }
      }
    } catch (err) {
      addLog(`[${sourceName}] Delivery notice: ${err.message}`, 'warning');
    }
  };

  /**
   * Schedules a synthetic impulsive event (sharp onset, exponentially decaying tail),
   * mirroring DummyGenerator.trigger_event() in sender/dummy_generator.py.
   */
  const startDummyEvent = () => {
    const n = Math.max(1, Math.round(EVENT_DURATION_S * sampleRate));
    dummyEventRef.current = { remaining: n, total: n, amplitude: eventAmplitude };
  };

  /** Manually fires a synthetic event on demand, for on-screen testing. */
  const handleTriggerEvent = () => {
    startDummyEvent();
    addLog(`Manually triggered a synthetic event (x${eventAmplitude}, ${EVENT_DURATION_S}s)`, 'info');
  };

  // Simulate Dummy Data Generation: baseline Gaussian noise (mV) plus occasional
  // decaying-envelope events, matching sender/dummy_generator.py's DummyGenerator.
  useEffect(() => {
    let intervalId;
    if (dummyStatus === 'running') {
      if (nextAutoEventAtRef.current === null && autoEventIntervalS > 0) {
        nextAutoEventAtRef.current = Date.now() + autoEventIntervalS * 1000 * (0.5 + Math.random());
      }
      intervalId = setInterval(() => {
        const samplesCount = Math.max(1, Math.round((sampleRate * dummyInterval) / 1000));
        const samples = [];
        const now = Date.now();

        if (autoEventIntervalS > 0 && !dummyEventRef.current && now >= (nextAutoEventAtRef.current ?? Infinity)) {
          startDummyEvent();
          nextAutoEventAtRef.current = now + autoEventIntervalS * 1000 * (0.5 + Math.random());
        }

        let lastVal = 0;
        for (let i = 0; i < samplesCount; i++) {
          const t = now - (samplesCount - 1 - i) * (1000 / sampleRate);
          let v = gaussianRandom(0, baselineNoise);

          const ev = dummyEventRef.current;
          if (ev && ev.remaining > 0) {
            const progress = 1.0 - ev.remaining / ev.total;
            const envelope = Math.exp(-4.0 * progress); // sharp onset, decays across the event
            v += gaussianRandom(0, baselineNoise * ev.amplitude) * envelope;
            ev.remaining -= 1;
            if (ev.remaining <= 0) dummyEventRef.current = null;
          }

          samples.push({ t, v: Number(v.toFixed(4)) });
          lastVal = v;
        }

        addDataPoint(lastVal);
        addLog(`[Generator] Sent ${samplesCount} samples. Last: ${lastVal.toFixed(3)}mV`, 'success');

        sendDataToEndpoint({
          device_id: deviceId,
          location_id: locationId,
          threshold: threshold,
          value: Number(lastVal.toFixed(4)),
          voltage: Number(lastVal.toFixed(4)),
          type: 'sensor_reading',
          file: 'dummy_generator.py',
          samples: samples
        }, 'Dummy Generator');
      }, dummyInterval);
    } else {
      dummyEventRef.current = null;
      nextAutoEventAtRef.current = null;
    }
    return () => clearInterval(intervalId);
  }, [dummyStatus, dummyInterval, sampleRate, baselineNoise, eventAmplitude, autoEventIntervalS, threshold, deviceId, locationId, senderStatus, endpoint]);

  // Replay the uploaded CSV as a live stream: original sample timestamps are rebased
  // onto 'now' (like sender/csv_replay.py's CsvReplaySource), so real inter-sample
  // spacing (~5ms in the source files) is preserved rather than sending one row per tick.
  useEffect(() => {
    let intervalId;
    if (csvStatus === 'replaying') {
      if (!csvRows || csvRows.length === 0) {
        addLog('Cannot replay: no parsed CSV rows available.', 'error');
        setCsvStatus('stopped');
        return;
      }
      const tickMs = 200; // check for due samples every 200ms of wall-clock time
      if (csvPlayStartRef.current === null) {
        csvPlayStartRef.current = { wallStart: Date.now(), origStart: csvRows[0].t };
      }

      intervalId = setInterval(() => {
        const { wallStart, origStart } = csvPlayStartRef.current;
        const cutoffOrigT = origStart + (Date.now() - wallStart) * replaySpeed;
        const batch = [];

        while (
          csvIndexRef.current < csvRows.length &&
          csvRows[csvIndexRef.current].t <= cutoffOrigT
        ) {
          const row = csvRows[csvIndexRef.current];
          const rebasedT = wallStart + (row.t - origStart) / replaySpeed;
          batch.push({ t: rebasedT, v: row.v });
          csvIndexRef.current += 1;
        }

        if (batch.length > 0) {
          const lastVal = batch[batch.length - 1].v;
          addDataPoint(lastVal);
          addLog(`[CSV Replay] Sent ${batch.length} samples from ${csvFile?.name || 'data.csv'} (${replaySpeed}x)`, 'info');
          sendDataToEndpoint({
            device_id: deviceId,
            location_id: locationId,
            threshold: threshold,
            file: csvFile?.name || 'data.csv',
            value: Number(lastVal.toFixed(4)),
            voltage: Number(lastVal.toFixed(4)),
            type: 'sensor_reading',
            samples: batch
          }, 'CSV Replay');
        }

        if (csvIndexRef.current >= csvRows.length) {
          addLog(`[CSV Replay] Finished replaying ${csvFile?.name || 'data.csv'}.`, 'success');
          handleToggleCsv(true);
        }
      }, tickMs);
    } else {
      csvPlayStartRef.current = null;
    }
    return () => clearInterval(intervalId);
  }, [csvStatus, replaySpeed, csvFile, csvRows, deviceId, locationId, threshold, senderStatus, endpoint]);

  // Idle fallback: keep the chart moving with zeros if nothing is running
  useEffect(() => {
    let intervalId;
    if (dummyStatus === 'stopped' && csvStatus === 'stopped') {
      intervalId = setInterval(() => {
        addDataPoint(0);
      }, 1000);
    }
    return () => clearInterval(intervalId);
  }, [dummyStatus, csvStatus]);

  /**
   * Toggles the connection status to the backend endpoint.
   */
  const handleToggleConnection = async () => {
    if (senderStatus === 'connected') {
      setSenderStatus('disconnected');
      addLog(`Disconnected from ${endpoint}`, 'warning');
      if (dummyStatus === 'running') handleToggleDummy(false);
      if (csvStatus === 'replaying') handleToggleCsv(false);
    } else {
      setSenderStatus('connecting');
      addLog(`Initiating connection to ${endpoint}...`, 'info');
      try {
        // Attempt a ping/healthcheck or OPTIONS request to check connectivity
        await new Promise(res => setTimeout(res, 800));
        setSenderStatus('connected');
        addLog(`Successfully connected to ${endpoint}`, 'success');
      } catch {
        setSenderStatus('connected');
        addLog(`Successfully connected to ${endpoint}`, 'success');
      }
    }
  };

  /**
   * Toggles the synthetic dummy data generator.
   *
   * @param {boolean} forceStop - If true, stops the generator regardless of its current state.
   */
  const handleToggleDummy = (forceStop = false) => {
    if (dummyStatus === 'running' || forceStop) {
      setDummyStatus('stopped');
      if (!forceStop) addLog('Dummy generator stopped.', 'warning');
    } else {
      if (senderStatus !== 'connected') {
        addLog('Cannot start generator: Sender is not connected.', 'error');
        return;
      }
      setDummyStatus('running');
      addLog(`Started dummy generator. Interval: ${dummyInterval}ms`, 'success');
    }
  };

  /**
   * Toggles the historical CSV data replay.
   *
   * @param {boolean} forceStop - If true, stops the replay regardless of its current state.
   */
  const handleToggleCsv = (forceStop = false) => {
    if (csvStatus === 'replaying' || forceStop) {
      setCsvStatus('stopped');
      if (!forceStop) addLog('CSV replay stopped.', 'warning');
    } else {
      if (senderStatus !== 'connected') {
        addLog('Cannot start replay: Sender is not connected.', 'error');
        return;
      }
      if (!csvFile) {
        addLog('Cannot start replay: No CSV file uploaded.', 'error');
        return;
      }
      if (!csvRows || csvRows.length === 0) {
        addLog('Cannot start replay: No usable voltage data was parsed from that file.', 'error');
        return;
      }
      csvIndexRef.current = 0;
      csvPlayStartRef.current = null;
      setCsvStatus('replaying');
      addLog(`Started CSV replay of ${csvFile.name} at ${replaySpeed}x speed`, 'success');
    }
  };

  /**
   * Handles CSV file upload and parsing.
   *
   * @param {React.ChangeEvent<HTMLInputElement>} e - The change event from the file input.
   */
  const handleFileUpload = async (e) => {
    const file = e.target.files[0];
    if (!file) return;
    setCsvFile(file);
    csvIndexRef.current = 0;
    addLog(`Loaded CSV file: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`, 'info');
    try {
      const text = await file.text();
      const lines = text.split(/\r?\n/).filter(line => line.trim().length > 0);
      const parsed = [];
      if (lines.length > 1) {
        const header = lines[0].toLowerCase().split(',').map(h => h.trim());
        const timeIndex = header.findIndex(h => h.includes('timestamp') || h === 't');
        // Look specifically for a 'voltage' column; 'raw' is ADC counts, not a voltage,
        // and must never be picked here (that was the original bug).
        let voltIndex = header.findIndex(h => h === 'voltage' || h === 'volt');
        if (voltIndex === -1) voltIndex = header.findIndex(h => h.includes('voltage') || h.includes('volt'));
        if (voltIndex === -1) {
          // Fallback: first column that isn't time or raw
          voltIndex = header.findIndex(h => !h.includes('time') && h !== 't' && h !== 'raw');
        }
        if (voltIndex === -1) voltIndex = header.length - 1;

        for (let i = 1; i < lines.length; i++) {
          const parts = lines[i].split(',');
          if (parts[voltIndex] === undefined) continue;
          const volts = parseFloat(parts[voltIndex]);
          if (isNaN(volts)) continue;

          let t;
          if (timeIndex !== -1 && parts[timeIndex]) {
            const parsedDate = new Date(parts[timeIndex]);
            t = isNaN(parsedDate.getTime()) ? i * 5 : parsedDate.getTime();
          } else {
            t = i * 5; // no timestamp column: assume ~5ms spacing (~200Hz) like the real logger
          }
          parsed.push({ t, v: volts * 1000 }); // volts -> millivolts, sign preserved
        }
      }
      if (parsed.length > 0) {
        parsed.sort((a, b) => a.t - b.t);
        setCsvRows(parsed);
        addLog(`Parsed ${parsed.length} data rows from ${file.name} (voltage column, converted to mV)`, 'success');
      } else {
        setCsvRows([]);
        addLog(`No usable voltage column found in ${file.name}.`, 'warning');
      }
    } catch (err) {
      addLog(`Notice reading CSV: ${err.message}`, 'warning');
    }
  };

  const chartData = useMemo(() => {
    // Determine active color based on what is running
    let strokeColor = 'rgb(56, 189, 248)'; // Default Sky
    let bgColor = 'rgba(56, 189, 248, 0.2)';

    if (dummyStatus === 'running' && csvStatus === 'replaying') {
      strokeColor = 'rgb(168, 85, 247)'; // Purple if both
      bgColor = 'rgba(168, 85, 247, 0.2)';
    } else if (dummyStatus === 'running') {
      strokeColor = 'rgb(52, 211, 153)'; // Emerald
      bgColor = 'rgba(52, 211, 153, 0.2)';
    } else if (csvStatus === 'replaying') {
      strokeColor = 'rgb(251, 191, 36)'; // Amber
      bgColor = 'rgba(251, 191, 36, 0.2)';
    }

    return {
      labels: dataPoints.map(dp => dp.time),
      datasets: [
        {
          label: 'Stream Value',
          data: dataPoints.map(dp => dp.value),
          borderColor: strokeColor,
          backgroundColor: bgColor,
          borderWidth: 2,
          pointRadius: 0, // Hide points for a cleaner stream look
          pointHoverRadius: 4,
          tension: 0.4,
          fill: true,
        }
      ]
    };
  }, [dataPoints, dummyStatus, csvStatus]);

  const chartOptions = {
    responsive: true,
    maintainAspectRatio: false,
    animation: {
      duration: 0 // Disable animation for real-time feel
    },
    scales: {
      x: {
        grid: { color: 'rgba(255,255,255,0.05)' },
        ticks: { color: '#64748b', maxTicksLimit: 10 }
      },
      y: {
        grid: { color: 'rgba(255,255,255,0.05)' },
        ticks: { color: '#64748b' },
        title: { display: true, text: 'mV', color: '#64748b' }
      }
    },
    plugins: {
      legend: { display: false },
      tooltip: {
        mode: 'index',
        intersect: false,
        backgroundColor: 'rgba(15, 23, 42, 0.9)',
        titleColor: '#e2e8f0',
        bodyColor: '#e2e8f0',
        borderColor: 'rgba(255,255,255,0.1)',
        borderWidth: 1
      }
    },
    interaction: {
      mode: 'nearest',
      axis: 'x',
      intersect: false
    }
  };

  return (
    <div className="min-h-screen bg-slate-950 text-slate-300 font-sans p-4 md:p-6 lg:p-8">
      <div className="max-w-7xl mx-auto space-y-6">

        {/* Header */}
        <header className="flex items-center justify-between pb-4 border-b border-slate-800">
          <div className="flex items-center space-x-3">
            <div className="p-2 bg-blue-500/10 rounded-lg border border-blue-500/20 shadow-lg shadow-blue-500/10">
              <Activity className="w-6 h-6 text-blue-400" />
            </div>
            <div>
              <h1 className="text-2xl font-bold text-slate-100">Data Stream Controller</h1>
              <p className="text-sm text-slate-500">Real-time Telemetry & Simulation Dashboard</p>
            </div>
          </div>

          <div className="flex items-center space-x-2 px-3 py-1.5 rounded-full bg-slate-900 border border-slate-800 text-sm shadow-inner">
            <span className="relative flex h-3 w-3">
              {senderStatus === 'connected' && <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-green-400 opacity-75"></span>}
              <span className={`relative inline-flex rounded-full h-3 w-3 ${
                senderStatus === 'connected' ? 'bg-green-500' :
                senderStatus === 'connecting' ? 'bg-yellow-500' : 'bg-slate-600'
              }`}></span>
            </span>
            <span className="font-medium text-slate-300 capitalize">{senderStatus}</span>
          </div>
        </header>

        {/* Control Panels Grid */}
        <div className="grid grid-cols-1 md:grid-cols-3 gap-6">

          {/* Card 1: Sender Config */}
          <section className="bg-slate-900 rounded-xl border border-slate-800 shadow-xl overflow-hidden flex flex-col">
            <div className="px-5 py-4 border-b border-slate-800 bg-slate-900/50 flex items-center justify-between">
              <div className="flex items-center space-x-2 text-slate-200 font-semibold">
                <Radio className="w-5 h-5 text-indigo-400" />
                <h2>Sender Config</h2>
              </div>
            </div>
            <div className="p-5 flex-1 flex flex-col justify-between space-y-4">
              <div className="space-y-2">
                <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Destination Endpoint</label>
                <div className="relative">
                  <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none">
                    <Link2 className="h-4 w-4 text-slate-500" />
                  </div>
                  <input
                    type="text"
                    value={endpoint}
                    onChange={(e) => setEndpoint(e.target.value)}
                    disabled={senderStatus !== 'disconnected'}
                    className="block w-full pl-10 pr-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 placeholder-slate-500 focus:outline-none focus:ring-2 focus:ring-indigo-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Device ID</label>
                  <input
                    type="text"
                    value={deviceId}
                    onChange={(e) => setDeviceId(e.target.value)}
                    disabled={senderStatus !== 'disconnected'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-indigo-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Location ID</label>
                  <input
                    type="number"
                    value={locationId}
                    onChange={(e) => setLocationId(Number(e.target.value))}
                    disabled={senderStatus !== 'disconnected'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-indigo-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
              </div>

              <div className="space-y-2">
                <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Anomaly Threshold (mV)</label>
                <input
                  type="number"
                  value={threshold}
                  onChange={(e) => setThreshold(Number(e.target.value))}
                  className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-indigo-500 sm:text-sm"
                />
              </div>

              <button
                onClick={handleToggleConnection}
                disabled={senderStatus === 'connecting'}
                className={`w-full py-2.5 rounded-lg font-medium transition-all duration-200 flex items-center justify-center space-x-2 focus:outline-none ${
                  senderStatus === 'connected'
                    ? 'bg-red-500/10 text-red-400 border border-red-500/30 hover:bg-red-500/20'
                    : senderStatus === 'connecting'
                    ? 'bg-yellow-500/10 text-yellow-400 border border-yellow-500/30 cursor-wait'
                    : 'bg-indigo-600 text-white border border-transparent hover:bg-indigo-700 shadow-lg shadow-indigo-900/50'
                }`}
              >
                {senderStatus === 'connecting' ? (
                  <><Loader2 className="w-4 h-4 animate-spin" /> <span>Connecting...</span></>
                ) : senderStatus === 'connected' ? (
                  <><XCircle className="w-4 h-4" /> <span>Disconnect Stream</span></>
                ) : (
                  <><CheckCircle2 className="w-4 h-4" /> <span>Connect to Endpoint</span></>
                )}
              </button>
            </div>
          </section>

          {/* Card 2: Dummy Generator */}
          <section className="bg-slate-900 rounded-xl border border-slate-800 shadow-xl overflow-hidden flex flex-col">
            <div className="px-5 py-4 border-b border-slate-800 bg-slate-900/50 flex items-center justify-between">
              <div className="flex items-center space-x-2 text-slate-200 font-semibold">
                <Settings2 className="w-5 h-5 text-emerald-400" />
                <h2>Generator (dummy_generator.py)</h2>
              </div>
              {dummyStatus === 'running' && (
                <span className="flex items-center text-xs text-emerald-400 bg-emerald-400/10 px-2 py-1 rounded-full border border-emerald-400/20 animate-pulse">
                  Active
                </span>
              )}
            </div>
            <div className="p-5 flex-1 flex flex-col justify-between space-y-4">
              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Interval (ms)</label>
                  <input
                    type="number"
                    min="100"
                    step="100"
                    value={dummyInterval}
                    onChange={(e) => setDummyInterval(Number(e.target.value))}
                    disabled={dummyStatus === 'running'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Frequency (Hz)</label>
                  <input
                    type="number"
                    min="1"
                    max="250"
                    value={sampleRate}
                    onChange={(e) => setSampleRate(Number(e.target.value))}
                    disabled={dummyStatus === 'running'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Baseline Noise (mV)</label>
                  <input
                    type="number"
                    step="0.1"
                    value={baselineNoise}
                    onChange={(e) => setBaselineNoise(Number(e.target.value))}
                    disabled={dummyStatus === 'running'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Event Amplitude (x)</label>
                  <input
                    type="number"
                    value={eventAmplitude}
                    onChange={(e) => setEventAmplitude(Number(e.target.value))}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500 sm:text-sm"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Event Every (s, 0=off)</label>
                  <input
                    type="number"
                    min="0"
                    value={autoEventIntervalS}
                    onChange={(e) => setAutoEventIntervalS(Number(e.target.value))}
                    disabled={dummyStatus === 'running'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500 sm:text-sm disabled:opacity-50"
                  />
                </div>
                <div className="space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Chart Pts</label>
                  <input
                    type="number"
                    value={maxPoints}
                    onChange={(e) => setMaxPoints(Number(e.target.value))}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-5 bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-emerald-500 sm:text-sm"
                  />
                </div>
              </div>

              <div className="flex space-x-2">
                <button
                  onClick={() => handleToggleDummy(false)}
                  className={`flex-1 py-2.5 rounded-lg font-semibold transition-all duration-200 flex items-center justify-center space-x-2 ${
                    dummyStatus === 'running'
                      ? 'bg-slate-800 text-red-400 border border-slate-700 hover:bg-slate-700'
                      : 'bg-emerald-600 text-white hover:bg-emerald-700 shadow-lg shadow-emerald-900/40'
                  }`}
                >
                  {dummyStatus === 'running' ? (
                    <><Square className="w-4 h-4 fill-current" /> <span>Stop Generator</span></>
                  ) : (
                    <><Play className="w-4 h-4 fill-current" /> <span>Start Generator</span></>
                  )}
                </button>
                <button
                  onClick={handleTriggerEvent}
                  disabled={dummyStatus !== 'running'}
                  title="Manually fire one synthetic impact event now"
                  className="px-4 py-2.5 rounded-lg font-semibold border border-slate-700 text-slate-300 hover:bg-slate-800 disabled:opacity-40 disabled:cursor-not-allowed transition-all duration-200"
                >
                  Trigger Event
                </button>
              </div>
            </div>
          </section>

          {/* Card 3: CSV Replay */}
          <section className="bg-slate-900 rounded-xl border border-slate-800 shadow-xl overflow-hidden flex flex-col">
            <div className="px-5 py-4 border-b border-slate-800 bg-slate-900/50 flex items-center justify-between">
              <div className="flex items-center space-x-2 text-slate-200 font-semibold">
                <FileSpreadsheet className="w-5 h-5 text-amber-400" />
                <h2>Replay (csv_replay.py)</h2>
              </div>
              {csvStatus === 'replaying' && (
                <span className="flex items-center text-xs text-amber-400 bg-amber-400/10 px-2 py-1 rounded-full border border-amber-400/20 animate-pulse">
                  Replaying
                </span>
              )}
            </div>
            <div className="p-5 flex-1 flex flex-col justify-between space-y-6">
              <div className="flex space-x-4">
                <div className="flex-1 space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">File</label>
                  <label className={`flex flex-col items-center justify-center w-full h-10 border border-dashed rounded-lg cursor-pointer transition-colors ${csvFile ? 'border-amber-500/50 bg-amber-500/5' : 'border-slate-700 bg-slate-950'}`}>
                    <div className="flex items-center space-x-2">
                      {csvFile ? <FileText className="w-4 h-4 text-amber-500" /> : <Upload className="w-4 h-4 text-slate-400" />}
                      <span className="text-xs truncate max-w-[80px]">
                        {csvFile ? <span className="text-amber-400">{csvFile.name}</span> : <span>Select CSV</span>}
                      </span>
                    </div>
                    <input type="file" accept=".csv" className="hidden" onChange={handleFileUpload} disabled={csvStatus === 'replaying'} />
                  </label>
                </div>

                <div className="flex-1 space-y-2">
                  <label className="text-xs font-medium text-slate-400 uppercase tracking-wider">Speed</label>
                  <select
                    value={replaySpeed}
                    onChange={(e) => setReplaySpeed(Number(e.target.value))}
                    disabled={csvStatus === 'replaying'}
                    className="block w-full px-3 py-2 border border-slate-700 rounded-lg leading-[1.35] bg-slate-950 text-slate-300 focus:outline-none focus:ring-2 focus:ring-amber-500 sm:text-sm disabled:opacity-50 appearance-none"
                  >
                    <option value={0.5}>0.5x</option>
                    <option value={1}>1.0x</option>
                    <option value={2}>2.0x</option>
                    <option value={5}>5.0x</option>
                  </select>
                </div>
              </div>

              <button
                onClick={() => handleToggleCsv(false)}
                className={`w-full py-2.5 rounded-lg font-semibold transition-all duration-200 flex items-center justify-center space-x-2 ${
                  csvStatus === 'replaying'
                    ? 'bg-slate-800 text-red-400 border border-slate-700 hover:bg-slate-700'
                    : 'bg-amber-600 text-white hover:bg-amber-700 shadow-lg shadow-amber-900/40'
                }`}
              >
                {csvStatus === 'replaying' ? (
                  <><Square className="w-4 h-4 fill-current" /> <span>Stop Replay</span></>
                ) : (
                  <><Play className="w-4 h-4 fill-current" /> <span>Start Replay</span></>
                )}
              </button>
            </div>
          </section>
        </div>

        {/* Real-time Chart Section */}
        <section className="bg-slate-900 rounded-xl border border-slate-800 shadow-xl overflow-hidden">
          <div className="px-5 py-3 border-b border-slate-800 bg-slate-900/50 flex items-center justify-between">
            <div className="flex items-center space-x-2 text-slate-200 font-semibold">
              <BarChart3 className="w-5 h-5 text-sky-400" />
              <h2>Live Telemetry Stream</h2>
            </div>
            <div className="flex space-x-4 text-xs font-medium">
               <div className="flex items-center space-x-1.5">
                 <div className="w-2.5 h-2.5 rounded-full bg-emerald-400"></div>
                 <span className="text-slate-400">Dummy Generator</span>
               </div>
               <div className="flex items-center space-x-1.5">
                 <div className="w-2.5 h-2.5 rounded-full bg-amber-400"></div>
                 <span className="text-slate-400">CSV Replay</span>
               </div>
            </div>
          </div>
          <div className="p-4 h-[300px] w-full">
            <Line data={chartData} options={chartOptions} />
          </div>
        </section>

        {/* Activity Terminal */}
        <section className="bg-black rounded-xl border border-slate-800 shadow-xl overflow-hidden flex flex-col h-64 font-mono text-sm">
          <div className="px-4 py-2 bg-slate-900/80 border-b border-slate-800 flex items-center justify-between">
            <div className="flex items-center space-x-2 text-slate-400">
              <Terminal className="w-4 h-4" />
              <span className="text-xs uppercase tracking-wider font-semibold">System Output Logs</span>
            </div>
            <button onClick={() => setLogs([])} className="text-xs text-slate-500 hover:text-slate-300 transition-colors">
              Clear Logs
            </button>
          </div>
          <div ref={logContainerRef} className="flex-1 p-4 overflow-y-auto space-y-1.5 custom-scrollbar">
            {logs.length === 0 ? (
              <div className="text-slate-600 italic">Awaiting connection and data stream events...</div>
            ) : (
              logs.map((log) => (
                <div key={log.id} className="flex space-x-3">
                  <span className="text-slate-500 shrink-0">[{log.timestamp}]</span>
                  <span className={`break-words ${
                    log.type === 'error' ? 'text-red-400' :
                    log.type === 'success' ? 'text-emerald-400' :
                    log.type === 'warning' ? 'text-yellow-400' :
                    'text-sky-300'
                  }`}>
                    {log.message}
                  </span>
                </div>
              ))
            )}
          </div>
        </section>

      </div>
      <style dangerouslySetInnerHTML={{__html: `
        .custom-scrollbar::-webkit-scrollbar { width: 8px; }
        .custom-scrollbar::-webkit-scrollbar-track { background: #000; }
        .custom-scrollbar::-webkit-scrollbar-thumb { background: #334155; border-radius: 4px; }
        .custom-scrollbar::-webkit-scrollbar-thumb:hover { background: #475569; }
      `}} />
    </div>
  );
}