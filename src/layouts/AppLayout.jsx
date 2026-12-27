import { useEffect, useState, useRef } from 'react';
import { Outlet, NavLink, useLocation } from 'react-router-dom';
import {
  Activity,
  FlaskConical,
  Bell,
  BookOpen,
  Bot,
  Gauge,
  Calendar,
  CheckSquare,
  ChevronLeft,
  ChevronRight,
  Menu,
  Clock,
  Cpu,
  Folder,
  LayoutDashboard,
  Link2,
  Mail,
  Maximize2,
  Minus,
  Network,
  Rocket,
  Search,
  Settings,
  ShieldCheck,
  Sparkles,
  X,
  Zap
} from 'lucide-react';
import { useBackend } from '../context/BackendContext.jsx';

export default function AppLayout() {
  const { apiClient, loginDemo, username, liveEvents } = useBackend();
  const location = useLocation();
  const isResearch = location.pathname === '/' || location.pathname === '/research';
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState(false);
  // On phones the navigation is a drawer that opens over the page.
  const [isMobileNavOpen, setIsMobileNavOpen] = useState(false);
  useEffect(() => { setIsMobileNavOpen(false); }, [location.pathname]);
  const lastNotified = useRef(null);
  const lastWakedAt = useRef(null);
  const lastSpokenAt = useRef(null);

  /**
   * Hands-free: the backend raises `wake` when it hears "Hey Jarvis".
   * Bring the orb up so there is a face attached to the assistant that just
   * answered you. `revealOrb` always shows; `showOrb` would toggle it away if
   * it happened to already be visible.
   */
  useEffect(() => {
    const latest = (liveEvents || [])[0];
    if (!latest || latest.type !== 'wake') return;
    if (lastWakedAt.current === latest.timestamp) return;
    lastWakedAt.current = latest.timestamp;

    const bridge = typeof window !== 'undefined' ? window.secondBrain : null;
    if (bridge?.revealOrb) {
      bridge.revealOrb();
    } else if (bridge?.showOrb) {
      bridge.showOrb();
    }
  }, [liveEvents]);

  /**
   * Proactive voice: the backend decides WHAT is worth saying (priority gate,
   * quiet hours, cooldown, dedupe) and sends `speak`. The renderer only has to
   * open its mouth, so the policy lives in one place.
   */
  useEffect(() => {
    const latest = (liveEvents || [])[0];
    if (!latest || latest.type !== 'speak' || !latest.text) return;
    if (lastSpokenAt.current === latest.timestamp) return;
    lastSpokenAt.current = latest.timestamp;

    // A face for the voice.
    const bridge = typeof window !== 'undefined' ? window.secondBrain : null;
    if (latest.show_orb) {
      bridge?.revealOrb?.();
    }

    try {
      if (typeof window !== 'undefined' && window.speechSynthesis) {
        window.speechSynthesis.cancel();
        const utterance = new SpeechSynthesisUtterance(latest.text);
        utterance.rate = 1.02;
        utterance.pitch = 1.0;
        const voices = window.speechSynthesis.getVoices();
        const natural = voices.find(
          (v) => v.lang?.includes('en-GB') || v.name?.includes('Natural') || v.name?.includes('George')
        );
        if (natural) utterance.voice = natural;
        window.speechSynthesis.speak(utterance);
      }
    } catch {
      // Speech is a nicety; never let it break the shell.
    }
  }, [liveEvents]);

  /**
   * Surface mail-ingestion alerts as real OS notifications.
   *
   * The backend broadcasts a `mail_sync` event over /ws/live whenever an agent
   * pass ingests mail. In Electron the renderer can raise a native Windows
   * notification directly, so a deadline Jarvis found reaches the user even if
   * the window is buried.
   */
  useEffect(() => {
    const latest = (liveEvents || [])[0];
    if (!latest || latest.type !== 'mail_sync') return;
    if (lastNotified.current === latest.timestamp) return;
    lastNotified.current = latest.timestamp;

    const count = latest.ingested ?? 0;
    const actions = latest.actions ?? 0;
    if (!count) return;

    const title = actions
      ? `Jarvis: ${actions} new action item${actions > 1 ? 's' : ''}`
      : `Jarvis: ${count} new email${count > 1 ? 's' : ''} stored`;

    const body = `${latest.account || 'Mailbox'} - ${count} message${count > 1 ? 's' : ''} added to memory` +
      (actions ? `, ${actions} deadline${actions > 1 ? 's' : ''} detected.` : '.');

    try {
      if (typeof window !== 'undefined' && 'Notification' in window) {
        if (Notification.permission === 'granted') {
          new Notification(title, { body, silent: false });
        } else if (Notification.permission !== 'denied') {
          Notification.requestPermission().then((permission) => {
            if (permission === 'granted') new Notification(title, { body });
          });
        }
      }
    } catch {
      // notifications are a nicety - never let them break the shell
    }
  }, [liveEvents]);

  // Research sessions must not silently capture the screen or change the corpus.
  useEffect(() => {
    let cancelled = false;

    async function boot() {
      try {
        if (!apiClient.getToken()) await loginDemo('Immanuel');
        // Capture is started explicitly from project controls, not on application boot.
        if (cancelled) return;
      } catch (e) {
        console.warn('Boot note:', e);
      }
    }

    boot();

    const handleCapture = (cmd) => {
      if (cmd === 'pause') apiClient.pauseCapture().catch(() => {});
      else if (cmd === 'resume') apiClient.resumeCapture().catch(() => {});
    };
    const ipc = window.secondBrain;
    if (ipc?.onCaptureCommand) {
      ipc.onCaptureCommand(handleCapture);
    }

    return () => { cancelled = true; };
  }, [apiClient, loginDemo]);

  function minimize() { window.secondBrain?.minimize?.(); }
  function maximize() { window.secondBrain?.maximize?.(); }
  function closeApp() { window.secondBrain?.close?.(); }

  // Persistent primary working tabs
  const allWorkingTabs = [
    { label: 'Research Observatory', path: '/', icon: FlaskConical, badge: 'IEEE' },
    { label: 'Workspace', path: '/workspace', icon: LayoutDashboard },
    { label: 'AI Agent', path: '/agent', icon: Bot, badge: 'Qwen' },
    { label: 'Gmail', path: '/gmail', icon: Mail },
    { label: 'Knowledge', path: '/knowledge', icon: BookOpen },
    { label: 'Process Monitor', path: '/monitor', icon: Gauge, badge: 'LIVE' },
    { label: 'Memory Graph', path: '/memory-graph', icon: Network },
    { label: 'Memory Lab', path: '/memory-lab', icon: FlaskConical },
    { label: 'Integrations', path: '/integrations', icon: Link2 },
    { label: 'Settings', path: '/settings', icon: Settings },
  ];

  return (
    <div
      className="flex h-screen w-screen flex-col overflow-hidden bg-[#070a13] text-slate-100 font-sans select-none relative"
      style={{ height: '100dvh' }}
    >
      {/* ================= TOP STARK HUD HEADER ================= */}
      <header className="drag-region flex h-10 w-full shrink-0 items-center justify-between border-b border-cyan-500/20 bg-gradient-to-r from-slate-950 via-[#0a0f24] to-slate-950 px-3 text-xs backdrop-blur-2xl z-40">
        {/* Left: Stark AI OS Identity */}
        <div className="flex min-w-0 items-center gap-2.5 -webkit-app-region-no-drag">
          <button
            type="button"
            onClick={() => setIsMobileNavOpen(true)}
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded text-slate-300 hover:bg-white/10 md:hidden"
            aria-label="Open navigation"
          >
            <Menu size={16} />
          </button>
          <div className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full bg-cyan-400/15 border border-cyan-400/50 text-cyan-300 shadow-[0_0_12px_rgba(56,189,248,0.5)]">
            <Cpu size={12} className="animate-pulse" />
          </div>
          <span className="truncate font-mono text-[11px] font-bold tracking-widest text-cyan-300 uppercase">
            SECONDBRAIN<span className="hidden sm:inline"> // RESEARCH WORKSPACE</span>
          </span>
          <span className="hidden rounded bg-cyan-500/15 border border-cyan-400/30 px-1.5 py-0.2 text-[9px] font-mono text-cyan-300 font-semibold uppercase md:inline-block">
            OBSERVATORY
          </span>
        </div>

        {/* Right: Immanuel Profile & Window Controls */}
        <div className="flex items-center gap-2 -webkit-app-region-no-drag">
          
          <div className="hidden items-center gap-1.5 rounded-lg border border-white/5 bg-white/5 px-2.5 py-0.5 text-[11px] font-mono text-slate-300 sm:flex">
            <span className="text-cyan-400 font-bold uppercase">{username || 'IMMANUEL'}</span>
            <span className="text-slate-600">/</span>
            <span className="text-[10px] text-emerald-400 font-bold">OPERATOR</span>
          </div>

          <div className="hidden items-center border-l border-white/10 pl-1.5 md:flex">
            <button
              type="button"
              onClick={minimize}
              className="flex h-6 w-7 items-center justify-center text-slate-400 hover:bg-white/10 hover:text-white transition rounded"
              title="Minimize"
            >
              <Minus size={12} />
            </button>
            <button
              type="button"
              onClick={maximize}
              className="flex h-6 w-7 items-center justify-center text-slate-400 hover:bg-white/10 hover:text-white transition rounded"
              title="Maximize"
            >
              <Maximize2 size={11} />
            </button>
            <button
              type="button"
              onClick={closeApp}
              className="flex h-6 w-7 items-center justify-center text-slate-400 hover:bg-red-600 hover:text-white transition rounded"
              title="Close"
            >
              <X size={13} />
            </button>
          </div>
        </div>
      </header>

      {/* ================= MAIN DUAL-PANE SHELL ================= */}
      <div className="flex flex-1 min-h-0 min-w-0 overflow-hidden relative">
        {/* Left Persistent Navigation Rail (All 15 Working Tabs Visible) */}
        <aside
          className={`fixed inset-y-10 left-0 z-50 flex w-64 flex-col justify-between border-r border-cyan-500/15 bg-slate-950 backdrop-blur-2xl transition-transform duration-200 select-none md:static md:inset-auto md:z-30 md:translate-x-0 md:bg-slate-950/85 md:transition-all ${
            isMobileNavOpen ? 'translate-x-0' : '-translate-x-full'
          } ${isSidebarCollapsed ? 'md:w-14' : 'md:w-56'}`}
        >
          {/* Top Header inside Sidebar */}
          <div className="flex flex-col min-h-0 flex-1">
            <div className="flex items-center justify-between border-b border-white/5 px-3 py-2 shrink-0">
              {!isSidebarCollapsed && (
                <div className="flex items-center gap-2">
                  <span className="h-1.5 w-1.5 rounded-full bg-cyan-400" />
                  <span className="text-[10px] font-mono font-bold tracking-wider text-slate-400 uppercase">
                    Operating System
                  </span>
                </div>
              )}
              <button
                type="button"
                onClick={() => setIsSidebarCollapsed(!isSidebarCollapsed)}
                className={`hidden p-1 text-slate-400 hover:text-white hover:bg-white/10 rounded transition md:block ${
                  isSidebarCollapsed ? 'mx-auto' : ''
                }`}
                title={isSidebarCollapsed ? 'Expand Navigation' : 'Collapse Navigation'}
              >
                {isSidebarCollapsed ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
              </button>
            </div>

            {/* Navigation Tabs Stream */}
            <nav className="thin-scrollbar flex-1 overflow-y-auto p-1.5 space-y-0.5">
              {allWorkingTabs.map((item) => {
                const Icon = item.icon;
                const isActive = location.pathname === item.path;

                return (
                  <NavLink
                    key={item.path}
                    to={item.path}
                    title={isSidebarCollapsed ? item.label : undefined}
                    className={`group flex items-center gap-2.5 rounded-xl px-2.5 py-1.5 text-xs font-medium transition ${
                      isActive
                        ? 'border border-cyan-400/40 bg-cyan-500/15 text-cyan-300 font-bold shadow-[0_0_12px_rgba(56,189,248,0.2)]'
                        : 'text-slate-400 hover:bg-white/5 hover:text-slate-200'
                    } ${isSidebarCollapsed ? 'justify-center' : ''}`}
                  >
                    <Icon size={15} className={isActive ? 'text-cyan-300' : 'text-slate-500 group-hover:text-slate-300'} />
                    {!isSidebarCollapsed && (
                      <span className="truncate flex-1">{item.label}</span>
                    )}
                    {!isSidebarCollapsed && item.badge && (
                      <span className="rounded bg-cyan-400/10 border border-cyan-400/20 px-1.5 py-0.2 text-[8.5px] font-mono font-bold text-cyan-300">
                        {item.badge}
                      </span>
                    )}
                  </NavLink>
                );
              })}
            </nav>
          </div>

          {/* Bottom Telemetry Chip in Sidebar */}
          <div className="border-t border-white/5 p-2 shrink-0">
            {!isSidebarCollapsed ? (
              <div className="rounded-xl border border-white/5 bg-black/40 p-2 space-y-1">
                <div className="flex items-center justify-between text-[9.5px] font-mono text-slate-400">
                  <span>RESEARCH</span>
                  <span className="text-emerald-400 font-bold">INSPECT ACTUAL DATA</span>
                </div>
                <div className="flex items-center justify-between text-[9.5px] font-mono text-slate-400">
                  <span>EXPERIMENTS</span>
                  <span className="text-cyan-400 font-bold">ISOLATED RUNS</span>
                </div>
              </div>
            ) : (
              <div className="flex justify-center text-emerald-400" title="Research-first workspace">
                <ShieldCheck size={16} />
              </div>
            )}
          </div>
        </aside>

        {isMobileNavOpen && (
          <button
            type="button"
            aria-label="Close navigation"
            onClick={() => setIsMobileNavOpen(false)}
            className="fixed inset-x-0 bottom-0 top-10 z-40 bg-black/60 md:hidden"
          />
        )}

        {/* Main Application Viewport */}
        <div className="relative flex flex-1 flex-col min-h-0 min-w-0 overflow-hidden bg-[#070a13]">
          <div className="h-full w-full" data-workspace={isResearch ? 'research' : 'application'}><Outlet /></div>
        </div>
      </div>

    </div>
  );
}
