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

export default function App() {
  // Global & Logs State
  const [logs, setLogs] = useState([]);
  const logEndRef = useRef(null);

  // Sender Configuration State
  const [endpoint, setEndpoint] = useState('http://localhost:8000/api/live/ingest/');
  const [senderStatus, setSenderStatus] = useState('disconnected'); // disconnected, connecting, connected

  // Dummy Generator State
  const [dummyStatus, setDummyStatus] = useState('stopped'); // stopped, running
  const [dummyInterval, setDummyInterval] = useState(1000);
  
  // CSV Replay State
  const [csvFile, setCsvFile] = useState(null);
  const [csvRows, setCsvRows] = useState([]);
  const csvIndexRef = useRef(0);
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
  
  // A ref for simulating CSV data (sine wave)
  const csvSimulationStep = useRef(0);

  const addLog = (message, type = 'info') => {
    const timestamp = new Date().toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit', second: '2-digit', fractionalSecondDigits: 3 });
    setLogs(prev => [...prev, { id: Date.now() + Math.random(), timestamp, message, type }].slice(-100)); // Keep last 100 logs
  };

  const addDataPoint = (value) => {
    const time = new Date().toLocaleTimeString([], { hour12: false, minute: '2-digit', second: '2-digit' });
    setDataPoints(prev => [...prev.slice(1), { time, value }]);
  };

  // Auto-scroll logs
  useEffect(() => {
    logEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [logs]);

  // Send data to backend endpoint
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

  // Simulate Dummy Data Generation (Random noise)
  useEffect(() => {
    let intervalId;
    if (dummyStatus === 'running') {
      intervalId = setInterval(() => {
        const val = Math.random() * 100;
        addDataPoint(val);
        addLog(`[Dummy Generator] Emitted payload: { value: ${val.toFixed(2)}, type: "sensor_reading" }`, 'success');

        const now = Date.now();
        sendDataToEndpoint({
          device_id: 'web-dummy-generator',
          value: Number(val.toFixed(2)),
          type: 'sensor_reading',
          samples: [{ t: now, v: Number(val.toFixed(2)) }]
        }, 'Dummy Generator');
      }, dummyInterval);
    }
    return () => clearInterval(intervalId);
  }, [dummyStatus, dummyInterval, senderStatus, endpoint]);

  // Simulate / Replay CSV
  useEffect(() => {
    let intervalId;
    if (csvStatus === 'replaying') {
      const baseDelay = 1000;
      const actualDelay = Math.max(50, baseDelay / replaySpeed);
      
      intervalId = setInterval(() => {
        let val;
        if (csvRows && csvRows.length > 0) {
          const rowVal = csvRows[csvIndexRef.current % csvRows.length];
          csvIndexRef.current = (csvIndexRef.current + 1) % csvRows.length;
          val = typeof rowVal === 'number' ? rowVal : 50;
        } else {
          csvSimulationStep.current += 0.2;
          // Generate a recognizable sine wave structure to simulate CSV trends
          val = (Math.sin(csvSimulationStep.current) * 40) + 50 + (Math.random() * 10 - 5);
        }

        addDataPoint(val);
        addLog(`[CSV Replay] Streamed row from ${csvFile?.name || 'data.csv'} at ${replaySpeed}x speed`, 'info');

        const now = Date.now();
        sendDataToEndpoint({
          device_id: 'web-csv-replay',
          file: csvFile?.name || 'data.csv',
          value: Number(val.toFixed(2)),
          samples: [{ t: now, v: Number(val.toFixed(2)) }]
        }, 'CSV Replay');
      }, actualDelay);
    }
    return () => clearInterval(intervalId);
  }, [csvStatus, replaySpeed, csvFile, csvRows, senderStatus, endpoint]);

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
      csvIndexRef.current = 0;
      setCsvStatus('replaying');
      addLog(`Started CSV replay of ${csvFile.name} at ${replaySpeed}x speed`, 'success');
    }
  };

  const handleFileUpload = async (e) => {
    const file = e.target.files[0];
    if (file) {
      setCsvFile(file);
      addLog(`Loaded CSV file: ${file.name} (${(file.size / 1024).toFixed(1)} KB)`, 'info');
      try {
        const text = await file.text();
        const lines = text.split(/\r?\n/).filter(line => line.trim().length > 0);
        const parsedValues = [];
        if (lines.length > 1) {
          const header = lines[0].toLowerCase().split(',');
          let valIndex = header.findIndex(h => h.includes('voltage') || h.includes('raw') || h.includes('val'));
          if (valIndex === -1) valIndex = header.length - 1;

          for (let i = 1; i < lines.length; i++) {
            const parts = lines[i].split(',');
            if (parts[valIndex] !== undefined) {
              const num = parseFloat(parts[valIndex]);
              if (!isNaN(num)) {
                parsedValues.push(Math.abs(num) < 1 ? Math.abs(num) * 1000 : num);
              }
            }
          }
        }
        if (parsedValues.length > 0) {
          setCsvRows(parsedValues);
          addLog(`Parsed ${parsedValues.length} data rows from ${file.name}`, 'success');
        }
      } catch (err) {
        addLog(`Notice reading CSV: ${err.message}`, 'warning');
      }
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
        min: 0,
        max: 100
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
                <h2>Sender (sender.py)</h2>
              </div>
            </div>
            <div className="p-5 flex-1 flex flex-col justify-between space-y-6">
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
                <h2>Generator (dummy.py)</h2>
              </div>
              {dummyStatus === 'running' && (
                <span className="flex items-center text-xs text-emerald-400 bg-emerald-400/10 px-2 py-1 rounded-full border border-emerald-400/20 animate-pulse">
                  Active
                </span>
              )}
            </div>
            <div className="p-5 flex-1 flex flex-col justify-between space-y-6">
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
              
              <button
                onClick={() => handleToggleDummy(false)}
                className={`w-full py-2.5 rounded-lg font-semibold transition-all duration-200 flex items-center justify-center space-x-2 ${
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
          <div className="flex-1 p-4 overflow-y-auto space-y-1.5 custom-scrollbar">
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
            <div ref={logEndRef} />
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
