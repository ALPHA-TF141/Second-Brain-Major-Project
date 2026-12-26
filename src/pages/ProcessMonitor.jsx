/**
 * Process Monitor - see the whole app working, and the data it collects.
 *
 * One page, four questions answered from the same backend truth:
 *   1. What is it collecting right now?      -> pipeline board + live stream
 *   2. What did each stage actually produce? -> stage detail (text, rows, ids)
 *   3. What is in the database, live?        -> pulse counters + frame gallery
 *   4. Can this machine do the pipeline?     -> probes with repair hints
 *
 * Rule followed throughout: the UI never invents a status. Every tile renders
 * a trace event or a probe that the backend recorded on the real code path.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  Camera,
  CheckCircle2,
  ChevronRight,
  CircleSlash,
  Database,
  FlaskConical,
  Gauge,
  Loader2,
  Mail,
  Mic,
  Play,
  RefreshCw,
  RotateCcw,
  ScanLine,
  SkipForward,
  Sparkles,
  Terminal,
  Wifi,
  WifiOff
} from 'lucide-react';
import { openTraceStream, processApi } from '../services/processMonitor.js';
import './ProcessMonitor.css';

const SCREEN_STAGES = ['frame_captured', 'ocr_text', 'chunks', 'memory', 'embedding'];

const PIPELINE_ICONS = {
  screen: Camera,
  mail: Mail,
  social: ScanLine,
  voice: Mic,
  rag: Sparkles,
  research: FlaskConical,
  system: Terminal
};

const STATUS_META = {
  ok: { icon: CheckCircle2, tone: 'ok' },
  running: { icon: Loader2, tone: 'running', spin: true },
  failed: { icon: AlertTriangle, tone: 'failed' },
  blocked: { icon: CircleSlash, tone: 'blocked' },
  skipped: { icon: SkipForward, tone: 'skipped' },
  waiting: { icon: Loader2, tone: 'idle' },
  idle: { icon: Activity, tone: 'idle' }
};

function age(iso, now) {
  if (!iso) return '';
  const seconds = Math.max(0, Math.round((now - new Date(iso).getTime()) / 1000));
  if (seconds < 5) return 'just now';
  if (seconds < 60) return `${seconds}s ago`;
  if (seconds < 3600) return `${Math.round(seconds / 60)}m ago`;
  return `${Math.round(seconds / 3600)}h ago`;
}

function clockOffset(seconds) {
  if (seconds == null) return '—';
  const total = Math.floor(seconds);
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h ? `${h}:${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
    : `${m}:${String(s).padStart(2, '0')}`;
}

function StatusChip({ status }) {
  const meta = STATUS_META[status] || STATUS_META.idle;
  const Icon = meta.icon;
  return (
    <span className={`pm-chip pm-chip-${meta.tone}`}>
      <Icon size={11} className={meta.spin ? 'pm-spin' : undefined} />
      {status || 'idle'}
    </span>
  );
}

function StageTile({ stage, latest, selected, onSelect }) {
  const Icon = STATUS_META[latest?.status]?.icon || Activity;
  const tone = STATUS_META[latest?.status]?.tone || 'idle';
  return (
    <button
      type="button"
      className={`pm-stage pm-stage-${tone}${selected ? ' selected' : ''}`}
      onClick={() => onSelect(stage.key)}
      title={latest?.message || 'No event recorded yet'}
    >
      <span className="pm-stage-head">
        <Icon size={13} className={latest?.status === 'running' ? 'pm-spin' : undefined} />
        <span className="pm-stage-label">{stage.label}</span>
      </span>
      <span className="pm-stage-foot">
        <span className="pm-stage-value">
          {latest ? (latest.duration_ms != null ? `${latest.duration_ms} ms` : latest.status) : 'waiting'}
        </span>
        {latest && <span className="pm-stage-time">t+{clockOffset(latest.at)}</span>}
      </span>
      {latest?.message && <span className="pm-stage-msg">{latest.message}</span>}
    </button>
  );
}

function DetailValue({ value }) {
  if (value == null || value === '') return <span className="pm-muted">—</span>;
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') {
    return <span>{String(value)}</span>;
  }
  if (Array.isArray(value)) {
    if (!value.length) return <span className="pm-muted">empty list</span>;
    const allObjects = value.every((item) => item && typeof item === 'object');
    if (!allObjects) return <span>{value.map((item) => String(item)).join(', ')}</span>;
    return (
      <div className="pm-object-list">
        {value.slice(0, 8).map((item, index) => (
          <div key={index} className="pm-object-item">
            {Object.entries(item).map(([key, cell]) => (
              <div key={key} className="pm-object-row">
                <span className="pm-object-key">{key}</span>
                <span className="pm-object-val">{String(cell)}</span>
              </div>
            ))}
          </div>
        ))}
      </div>
    );
  }
  return (
    <div className="pm-object-list">
      <div className="pm-object-item">
        {Object.entries(value).slice(0, 14).map(([key, cell]) => (
          <div key={key} className="pm-object-row">
            <span className="pm-object-key">{key}</span>
            <span className="pm-object-val">{String(cell)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function StageDetail({ pipeline, stageKey, stageRecord, onClose }) {
  const stageInfo = (pipeline?.available_stages || []).find((item) => item.key === stageKey);
  return (
    <div className="pm-detail">
      <div className="pm-detail-head">
        <div>
          <p className="pm-eyebrow">
            {pipeline?.label} / stage
          </p>
          <h3>{stageInfo?.label || stageKey}</h3>
        </div>
        <div className="pm-detail-actions">
          {stageRecord && <StatusChip status={stageRecord.status} />}
          <button type="button" onClick={onClose} className="pm-ghost-button">Close</button>
        </div>
      </div>

      {!stageRecord && (
        <p className="pm-muted">
          No event for this stage yet. It appears the first time the pipeline reaches it -
          run a single step or a full sweep below, or start capture.
        </p>
      )}

      {stageRecord && (
        <>
          <div className="pm-detail-meta">
            <span>t+{clockOffset(stageRecord.at)}</span>
            <span>wall {new Date(stageRecord.wall).toLocaleTimeString()}</span>
            {stageRecord.duration_ms != null && <span>{stageRecord.duration_ms} ms</span>}
            {stageRecord.id != null && <span>event #{stageRecord.id}</span>}
          </div>
          {stageRecord.message && <p className="pm-detail-message">{stageRecord.message}</p>}
          {stageRecord.error && (
            <pre className="pm-error-box">{stageRecord.error}</pre>
          )}
          <h4 className="pm-detail-subtitle">Data this stage produced</h4>
          <DetailValue value={stageRecord.value} />
        </>
      )}
    </div>
  );
}

function ProbeRow({ probe }) {
  return (
    <div className={`pm-probe pm-probe-${probe.status}`}>
      <span className="pm-probe-dot" />
      <div className="pm-probe-body">
        <div className="pm-probe-line">
          <strong>{probe.label}</strong>
          <span className="pm-probe-status">{probe.status}</span>
        </div>
        <p>{probe.detail}</p>
        {probe.hint && <p className="pm-probe-hint">Fix: {probe.hint}</p>}
      </div>
    </div>
  );
}

export default function ProcessMonitor() {
  const [trace, setTrace] = useState(null);
  const [pulse, setPulse] = useState(null);
  const [probes, setProbes] = useState(null);
  const [events, setEvents] = useState([]);
  const [streamState, setStreamState] = useState('idle');
  const [selected, setSelected] = useState({ pipeline: 'screen', stage: 'frame_captured' });
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [now, setNow] = useState(() => Date.now());
  const [frame, setFrame] = useState(null);
  const [frameKey, setFrameKey] = useState(0);
  const [sweepResult, setSweepResult] = useState(null);
  // Capture the real desktop by default. Off = always use the labelled synthetic test frame.
  const [useRealScreen, setUseRealScreen] = useState(true);
  const [demoCount, setDemoCount] = useState(3);
  const [demoTopic, setDemoTopic] = useState('study notes');
  const [groupCycles, setGroupCycles] = useState(true);
  const lastEventId = useRef(0);
  const bottomRef = useRef(null);
  const [follow, setFollow] = useState(true);

  const selectedPipeline = useMemo(
    () => trace?.pipelines?.find((pipeline) => pipeline.key === selected.pipeline) || trace?.pipelines?.[0],
    [trace, selected.pipeline]
  );

  const run = useCallback(async (label, action) => {
    setBusy(label);
    setError('');
    setNotice('');
    try {
      return await action();
    } catch (exc) {
      setError(String(exc?.message || exc));
      return null;
    } finally {
      setBusy('');
    }
  }, []);

  const loadTrace = useCallback(async () => {
    try {
      const data = await processApi.trace();
      setTrace(data);
      const recent = data.events || [];
      if (recent.length) {
        lastEventId.current = Math.max(lastEventId.current, recent[recent.length - 1].id);
        // Merge with anything the SSE stream already delivered while this
        // request was in flight, keyed by event id, keeping chronological order.
        setEvents((current) => {
          const byId = new Map();
          [...recent, ...current].forEach((event) => byId.set(event.id, event));
          return [...byId.values()].sort((a, b) => a.id - b.id);
        });
      }
      return data;
    } catch (exc) {
      setError(String(exc?.message || exc));
      return null;
    }
  }, []);

  const loadPulse = useCallback(async () => {
    try {
      setPulse(await processApi.pulse());
    } catch {
      /* pulse failures show as dashes, never as a toast storm */
    }
  }, []);

  const loadProbes = useCallback(async () => {
    try {
      setProbes(await processApi.probes());
    } catch (exc) {
      setError(String(exc?.message || exc));
    }
  }, []);

  // Initial load + slow polling of the numbers that only the DB knows.
  useEffect(() => {
    loadTrace();
    loadProbes();
    loadPulse();
    const poll = setInterval(loadPulse, 5000);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    return () => {
      clearInterval(poll);
      clearInterval(tick);
    };
  }, [loadTrace, loadProbes, loadPulse]);

  // Live trace stream. Resubscribed when the page remounts; EventSource
  // reconnects internally and resumes from the last id it sent.
  useEffect(() => {
    const dispose = openTraceStream({
      afterId: lastEventId.current,
      onState: setStreamState,
      onEvent: (event) => {
        lastEventId.current = Math.max(lastEventId.current, event.id);
        setEvents((current) => [...current.slice(-600), event]);
        setTrace((current) => {
          if (!current) return current;
          return {
            ...current,
            pipelines: current.pipelines.map((pipeline) => {
              if (pipeline.key !== event.pipeline) return pipeline;
              const latestRun = pipeline.latest_run
                ? {
                    ...pipeline.latest_run,
                    stages: { ...pipeline.latest_run.stages, [event.stage]: {
                      status: event.status,
                      at: event.at,
                      wall: event.wall,
                      value: event.value,
                      message: event.message,
                      duration_ms: event.duration_ms,
                      error: event.error,
                      id: event.id
                    } }
                  }
                : null;
              return {
                ...pipeline,
                latest_run: latestRun,
                counts: {
                  ...pipeline.counts,
                  [event.status]: (pipeline.counts?.[event.status] || 0) + 1
                }
              };
            })
          };
        });
      }
    });
    return dispose;
  }, []);

  useEffect(() => {
    if (follow) bottomRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
  }, [events, follow]);

  const latestStages = useMemo(() => {
    const stages = selectedPipeline?.latest_run?.stages || {};
    return Object.fromEntries(Object.entries(stages));
  }, [selectedPipeline]);

  const stageRecord = latestStages[selected.stage];

  const runStep = async (stage) => {
    const result = await run(`step:${stage}`, () => processApi.step(stage, frame, useRealScreen));
    if (result) {
      if (result.frame) {
        setFrame(result.frame);
        setFrameKey((value) => value + 1);
      }
      setSelected({ pipeline: 'screen', stage });
      setNotice(result.message || '');
      await loadTrace();
      await loadPulse();
    }
  };

  const runSweep = async () => {
    const result = await run('sweep', () => processApi.sweep(useRealScreen));
    if (result) {
      setSweepResult(result);
      if (result.frame) {
        setFrame(result.frame);
        setFrameKey((value) => value + 1);
      }
      setSelected({ pipeline: 'screen', stage: 'frame_captured' });
      await loadTrace();
      await loadPulse();
    }
  };

  const runDemo = async () => {
    const result = await run('demo', () => processApi.demoData(demoCount, demoTopic));
    if (result) {
      setNotice(`Seeded ${result.seeded?.length || 0} raw sample memory row(s) - labelled as a data seed, not a pipeline run.`);
      await loadTrace();
      await loadPulse();
    }
  };

  const resetTrace = async () => {
    await run('reset', () => processApi.reset());
    setEvents([]);
    setSweepResult(null);
    lastEventId.current = 0;
    await loadTrace();
  };

  // One capture cycle = every screen stage event carrying the same
  // screenshot_id. The backend stamps that id on all five stages, so a cycle
  // can be reconstructed even when mail/rag events interleave in the stream.
  const cycles = useMemo(() => {
    const byFrame = new Map();
    events
      .filter((event) => event.pipeline === 'screen' && event.data?.screenshot_id)
      .forEach((event) => {
        const id = event.data.screenshot_id;
        if (!byFrame.has(id)) {
          byFrame.set(id, { screenshotId: id, stages: {}, first: event.at, last: event.at });
        }
        const cycle = byFrame.get(id);
        cycle.stages[event.stage] = event;
        cycle.first = Math.min(cycle.first, event.at);
        cycle.last = Math.max(cycle.last, event.at);
      });
    return [...byFrame.values()].sort((a, b) => b.first - a.first);
  }, [events]);

  const tables = pulse?.tables || {};
  const hardware = probes?.hardware || trace?.hardware || {};
  const captureActive = pulse?.services?.capture?.is_active;
  const capturePaused = pulse?.services?.capture?.is_paused;
  const ocr = pulse?.services?.ocr || {};

  const streamMeta = {
    open: { label: 'LIVE', tone: 'on' },
    reconnecting: { label: 'SYNCING', tone: 'wait' },
    idle: { label: 'MISSING', tone: 'off' },
    'no-token': { label: 'SIGN IN', tone: 'off' },
    error: { label: 'MISSING', tone: 'off' }
  }[streamState] || { label: streamState, tone: 'off' };

  return (
    <div className="pm-root thin-scrollbar">
      <header className="pm-header">
        <div>
          <p className="pm-eyebrow"><Gauge size={12} /> Second Brain / transparency module</p>
          <h1>Process Monitor</h1>
          <p className="pm-lede">
            Watch the app work: every screen capture, OCR pass, chunk, memory row, vector,
            mail sweep, retrieval and research run is recorded as it happens on the real code
            path. No demo rows are invented here - the seed button is labelled separately.
          </p>
        </div>
        <div className="pm-header-side">
          <span className={`pm-live pm-live-${streamMeta.tone}`}>
            {streamState === 'open' ? <Wifi size={12} /> : <WifiOff size={12} />}
            {streamMeta.label}
          </span>
          <span className="pm-clock">{clockOffset(trace?.meta?.clock?.now)} uptime</span>
          <button type="button" className="pm-ghost-button" onClick={() => { loadTrace(); loadPulse(); loadProbes(); }}>
            <RefreshCw size={12} /> Refresh
          </button>
        </div>
      </header>

      {error && (
        <div className="pm-banner pm-banner-error">
          <AlertTriangle size={14} /> {error}
        </div>
      )}
      {notice && (
        <div className="pm-banner pm-banner-info">
          <CheckCircle2 size={14} /> {notice}
        </div>
      )}

      {/* ---------------- KPI strip: read from the actual tables ---------------- */}
      <section className="pm-kpis">
        <div className="pm-kpi">
          <span>Frames captured</span>
          <strong>{tables.screenshots ?? '—'}</strong>
          <small>{tables.screenshots_10m ?? 0} in the last 10 min</small>
        </div>
        <div className="pm-kpi">
          <span>OCR extracted</span>
          <strong>{tables.extracted_text ?? '—'}</strong>
          <small>{tables.ocr_failed ?? 0} failed</small>
        </div>
        <div className="pm-kpi">
          <span>Chunks / memories</span>
          <strong>{tables.semantic_chunks ?? '—'} / {tables.memories ?? '—'}</strong>
          <small>{tables.vector_memory ?? 0} embedded · {tables.memories_10m ?? 0} new in 10 min</small>
        </div>
        <div className="pm-kpi">
          <span>Events recorded</span>
          <strong>{trace?.meta?.event_count ?? 0}</strong>
          <small>{trace?.meta?.buffered_events ?? 0} buffered · {trace?.meta?.subscribers ?? 0} watcher(s)</small>
        </div>
      </section>

      {/* ---------------- pipeline board ---------------- */}
      <section className="pm-panel">
        <div className="pm-panel-head">
          <div>
            <h2>Collection pipelines</h2>
            <p>Click a pipeline to inspect its stages and the data each one produced.</p>
          </div>
          <div className="pm-controls">
            <button type="button" className="pm-ghost-button" onClick={resetTrace} disabled={busy === 'reset'}>
              <RotateCcw size={12} /> Clear trace
            </button>
          </div>
        </div>

        <div className="pm-pipeline-tabs">
          {(trace?.pipelines || []).map((pipeline) => {
            const Icon = PIPELINE_ICONS[pipeline.key] || Activity;
            const latest = pipeline.latest_run;
            const active = selected.pipeline === pipeline.key;
            const lastAt = latest ? Object.values(latest.stages).map((s) => s.wall).sort().pop() : null;
            return (
              <button
                type="button"
                key={pipeline.key}
                className={`pm-pipeline-tab${active ? ' selected' : ''}`}
                onClick={() => setSelected({ pipeline: pipeline.key, stage: pipeline.available_stages?.[0]?.key })}
              >
                <Icon size={14} />
                <span>{pipeline.label}</span>
                <small>{lastAt ? age(lastAt, now) : 'no runs yet'}</small>
              </button>
            );
          })}
        </div>

        {selectedPipeline && (
          <>
            <p className="pm-pipeline-desc">{selectedPipeline.description}</p>
            <div className="pm-stages">
              {selectedPipeline.available_stages.map((stage) => (
                <StageTile
                  key={stage.key}
                  stage={stage}
                  latest={latestStages[stage.key]}
                  selected={selected.stage === stage.key}
                  onSelect={(key) => setSelected({ pipeline: selectedPipeline.key, stage: key })}
                />
              ))}
            </div>
            <StageDetail
              pipeline={selectedPipeline}
              stageKey={selected.stage}
              stageRecord={stageRecord}
              onClose={() => setSelected({
                pipeline: selectedPipeline.key,
                stage: selectedPipeline.available_stages?.[0]?.key || ''
              })}
            />
          </>
        )}
      </section>

      {/* ---------------- single-step + sweep + seed ---------------- */}
      <section className="pm-panel">
        <div className="pm-panel-head">
          <div>
            <h2>Run the screen pipeline yourself</h2>
            <p>
              One click per stage, using the same services the background loop uses. Each step
              records an event in the stage above and writes real rows you can find in
              Knowledge. On a machine without a display a clearly-labelled synthetic frame is
              used; the event says which one it was.
            </p>
          </div>
        </div>

        <div className="pm-runner">
          <div className="pm-frame">
            {frame ? (
              <>
                <img
                  key={frameKey}
                  src={processApi.screenshotUrl(frame.screenshot_id)}
                  alt={`Captured frame ${frame.screenshot_id}`}
                />
                <div className="pm-frame-meta">
                  <span>frame #{frame.screenshot_id}</span>
                  <span>session #{frame.session_id}</span>
                  {frame.text && <span>{frame.text.length} OCR chars</span>}
                  {frame.memory_ids?.length > 0 && <span>{frame.memory_ids.length} memories</span>}
                </div>
              </>
            ) : (
              <div className="pm-frame-empty">
                <Camera size={22} />
                <p>No frame in this session yet.</p>
                <p className="pm-muted">Step 1 captures one and from then on it is carried between steps.</p>
              </div>
            )}
          </div>

          <div className="pm-runner-side">
            <div className="pm-step-buttons">
              {SCREEN_STAGES.map((stage, index) => (
                <button
                  type="button"
                  key={stage}
                  className="pm-step-button"
                  onClick={() => runStep(stage)}
                  disabled={busy.startsWith('step:') || busy === 'sweep'}
                >
                  <span className="pm-step-index">{index + 1}</span>
                  <span className="pm-step-name">{stage.replaceAll('_', ' ')}</span>
                  {busy === `step:${stage}` ? <Loader2 size={13} className="pm-spin" /> : <ChevronRight size={13} />}
                </button>
              ))}
            </div>
            <div className="pm-runner-actions">
              <button type="button" className="pm-primary" onClick={runSweep} disabled={busy === 'sweep' || busy.startsWith('step:')}>
                {busy === 'sweep' ? <Loader2 size={13} className="pm-spin" /> : <Play size={13} />}
                Run full sweep (all 5 stages)
              </button>
              <label className="pm-muted" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <input type="checkbox" checked={useRealScreen} onChange={(event) => setUseRealScreen(event.target.checked)} />
                Capture my real screen (falls back to a labelled test frame only when no display is available)
              </label>
              <p className="pm-muted">
                Runs capture → OCR → chunks → memory → embedding once, end to end, and reports
                every stage. The embedding stage is reported honestly as blocked when the model
                package is not installed.
              </p>
            </div>
          </div>
        </div>

        {sweepResult && (
          <div className="pm-sweep">
            <div className="pm-sweep-head">
              <strong>Sweep result</strong>
              <StatusChip status={sweepResult.status === 'ok' ? 'ok' : 'failed'} />
            </div>
            {(sweepResult.stages || []).map((step, index) => (
              <div key={index} className={`pm-sweep-row pm-sweep-${step.status}`}>
                <span className="pm-mono">{index + 1}</span>
                <strong>{step.trace?.label || step.stage || 'stage'}</strong>
                <StatusChip status={step.status} />
                <span className="pm-sweep-msg">{step.message}</span>
                <span className="pm-mono pm-muted">
                  {step.trace?.duration_ms != null ? `${step.trace.duration_ms} ms` : ''}
                </span>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* ---------------- live stream + probes ---------------- */}
      <div className="pm-grid">
        <section className="pm-panel pm-panel-stream">
          <div className="pm-panel-head">
            <div>
              <h2>Live event stream</h2>
              <p>Newest at the bottom. Every row is one recorded pipeline stage.</p>
            </div>
            <div className="pm-stream-tools">
              <label className="pm-toggle">
                <input type="checkbox" checked={groupCycles} onChange={(event) => setGroupCycles(event.target.checked)} />
                Group by cycle
              </label>
              <label className="pm-toggle">
                <input type="checkbox" checked={follow} onChange={(event) => setFollow(event.target.checked)} />
                Follow
              </label>
            </div>
          </div>
          <div className="pm-stream">
            {events.length === 0 && (
              <p className="pm-muted pm-empty">
                No events yet. Run a single step, a sweep, or start capture - each stage lands here.
              </p>
            )}
            {groupCycles && cycles.length > 0 && (
              <div className="pm-cycles">
                {cycles.slice(0, 12).map((cycle) => {
                  const done = SCREEN_STAGES.filter((stage) => cycle.stages[stage]);
                  const blocked = SCREEN_STAGES.some((stage) => ['failed', 'blocked'].includes(cycle.stages[stage]?.status));
                  return (
                    <div key={cycle.screenshotId} className={`pm-cycle${blocked ? ' pm-cycle-attention' : ''}`}>
                      <div className="pm-cycle-head">
                        <Camera size={12} />
                        <strong>Cycle · frame #{cycle.screenshotId}</strong>
                        <span className="pm-muted">t+{clockOffset(cycle.first)}</span>
                        <span className="pm-cycle-progress">{done.length}/{SCREEN_STAGES.length} stages</span>
                        <button
                          type="button"
                          className="pm-text-button"
                          onClick={() => window.open(processApi.screenshotUrl(cycle.screenshotId), '_blank', 'noopener')}
                          title="Open the stored JPEG for this frame in a new tab"
                        >
                          view frame
                        </button>
                      </div>
                      <div className="pm-cycle-stages">
                        {SCREEN_STAGES.map((stage, index) => {
                          const record = cycle.stages[stage];
                          return (
                            <div key={stage} className={`pm-cycle-stage pm-cycle-${record?.status || 'pending'}`}>
                              <span className="pm-cycle-index">{index + 1}</span>
                              <span className="pm-cycle-name">{stage.replaceAll('_', ' ')}</span>
                              {record ? <StatusChip status={record.status} /> : <span className="pm-muted">pending</span>}
                              {record?.duration_ms != null && (
                                <span className="pm-mono pm-muted">{record.duration_ms} ms</span>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
            {(!groupCycles || cycles.length === 0) && events.slice(-200).map((event) => {
              const Icon = PIPELINE_ICONS[event.pipeline] || Activity;
              return (
                <div key={event.id} className={`pm-event pm-event-${event.status}`}>
                  <span className="pm-event-time">{clockOffset(event.at)}</span>
                  <Icon size={12} className="pm-event-icon" />
                  <span className="pm-event-pipeline">{event.pipeline}</span>
                  <span className="pm-event-label">{event.label}</span>
                  <StatusChip status={event.status} />
                  <span className="pm-event-msg">{event.message}</span>
                  {event.duration_ms != null && <span className="pm-event-ms">{event.duration_ms} ms</span>}
                </div>
              );
            })}
            <div ref={bottomRef} />
          </div>
        </section>

        <section className="pm-panel">
          <div className="pm-panel-head">
            <div>
              <h2>What this machine can do</h2>
              <p>Read-only checks. Blocked rows carry the exact repair step.</p>
            </div>
            <button type="button" className="pm-ghost-button" onClick={loadProbes} disabled={busy === 'probes'}>
              <RefreshCw size={12} /> Re-check
            </button>
          </div>

          <div className="pm-hw">
            <div>
              <span className="pm-hw-key">OS</span>
              <span>{hardware.os || '—'} · {hardware.machine || ''}</span>
            </div>
            <div>
              <span className="pm-hw-key">Python</span>
              <span>{hardware.python || '—'}</span>
            </div>
            <div>
              <span className="pm-hw-key">CPU</span>
              <span>{hardware.cpu_percent != null ? `${hardware.cpu_percent}%` : '—'}</span>
            </div>
            <div>
              <span className="pm-hw-key">Memory used</span>
              <span>{hardware.memory_used_percent != null ? `${hardware.memory_used_percent}% of ${hardware.memory_total_gb} GB` : '—'}</span>
            </div>
            <div>
              <span className="pm-hw-key">Disk free</span>
              <span>{hardware.disk_free_gb != null ? `${hardware.disk_free_gb} GB` : '—'}</span>
            </div>
            <div>
              <span className="pm-hw-key">Database</span>
              <span>{pulse?.trace?.clock ? `${(tables.memories ?? 0)} memories, ${(tables.screenshots ?? 0)} frames` : '—'}</span>
            </div>
          </div>

          <div className="pm-probes">
            {(probes?.probes || []).map((probe) => <ProbeRow key={probe.key} probe={probe} />)}
            {!probes && <p className="pm-muted">Loading checks…</p>}
          </div>

          <div className="pm-services">
            <div>
              <Database size={12} />
              <span>Capture</span>
              <strong>
                {captureActive ? (capturePaused ? 'paused' : 'recording') : 'stopped'}
              </strong>
            </div>
            <div>
              <ScanLine size={12} />
              <span>OCR queue</span>
              <strong>{ocr.queued ?? 0}</strong>
            </div>
            <div>
              <Activity size={12} />
              <span>Latest memory</span>
              <strong>{pulse?.latest_memory ? `#${pulse.latest_memory.memory_id}` : 'none'}</strong>
            </div>
          </div>
        </section>
      </div>

      {/* ---------------- seed data ---------------- */}
      <section className="pm-panel">
        <div className="pm-panel-head">
          <div>
            <h2>Seed sample data (clearly labelled)</h2>
            <p>
              Writes raw memory rows straight into the database without running the pipeline.
              Useful to populate Knowledge and the Memory Lab before a first real capture. It
              appears in the trace as <code>system / demo_data</code>, never as a capture.
            </p>
          </div>
        </div>
        <div className="pm-seed">
          <label>
            Rows
            <input
              type="number"
              min="1"
              max="10"
              value={demoCount}
              onChange={(event) => setDemoCount(Math.max(1, Math.min(10, Number(event.target.value) || 1)))}
            />
          </label>
          <label className="pm-seed-topic">
            Topic
            <input value={demoTopic} onChange={(event) => setDemoTopic(event.target.value)} />
          </label>
          <button type="button" className="pm-ghost-button" onClick={runDemo} disabled={busy === 'demo'}>
            {busy === 'demo' ? <Loader2 size={12} className="pm-spin" /> : <Sparkles size={12} />}
            Insert sample rows
          </button>
        </div>
      </section>

      <footer className="pm-footer">
        Trace ring keeps the newest {trace?.meta?.max_events ?? 4000} events in memory; the
        database rows it describes are the permanent record.
        {captureActive && <span> Capture is recording now - live events will keep arriving.</span>}
        {!captureActive && <span> Capture is stopped; use the steps above to drive the pipeline.</span>}
      </footer>
    </div>
  );
}
