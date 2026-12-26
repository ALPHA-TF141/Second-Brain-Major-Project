import { Navigate, Route, Routes } from 'react-router-dom';
import AppLayout from '../layouts/AppLayout.jsx';
import Dashboard from '../pages/Dashboard.jsx';
import ResearchObservatory from '../pages/ResearchObservatory.jsx';
import AgentWorkspace from '../pages/AgentWorkspace.jsx';
import GmailWorkspace from '../pages/GmailWorkspace.jsx';
import KnowledgeWorkspace from '../pages/KnowledgeWorkspace.jsx';
import IntegrationsManager from '../pages/IntegrationsManager.jsx';
import MemoryLab from '../pages/MemoryLab.jsx';
import MemoryGraph from '../pages/MemoryGraph.jsx';
import ProcessMonitor from '../pages/ProcessMonitor.jsx';
import VoiceAssistant from '../pages/VoiceAssistant.jsx';
import Settings from '../pages/Settings.jsx';

export default function AppRoutes() {
  return (
    <Routes>
      <Route element={<AppLayout />}>
        {/* Home: memory store overview */}
        <Route path="/" element={<ResearchObservatory />} />
        <Route path="/research" element={<Navigate to="/" replace />} />
        <Route path="/workspace" element={<Dashboard />} />

        {/* RAG chat over the personal knowledge store */}
        <Route path="/agent" element={<AgentWorkspace />} />
        <Route path="/chat" element={<AgentWorkspace />} />

        {/* Mail ingestion workspace (Gmail via OAuth/IMAP) */}
        <Route path="/gmail" element={<GmailWorkspace />} />

        {/* Memory store browser */}
        <Route path="/knowledge" element={<KnowledgeWorkspace />} />

        {/* Transparency: every pipeline stage + the data it collects */}
        <Route path="/monitor" element={<ProcessMonitor />} />
        <Route path="/process" element={<ProcessMonitor />} />

        {/* Research layer demonstration: temporal PKG, conflicts,
            consolidation, forgetting, gaps and PersonalBrain-Bench */}
        <Route path="/memory-lab" element={<MemoryLab />} />

        {/* Personal knowledge graph: facts, provenance and user controls */}
        <Route path="/memory-graph" element={<MemoryGraph />} />

        {/* Web & social ingestion + connected accounts */}
        <Route path="/integrations" element={<IntegrationsManager />} />

        {/* Voice companion (wake word + speech I/O) */}
        <Route path="/voice" element={<VoiceAssistant />} />
        <Route path="/settings" element={<Settings />} />
      </Route>

      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  );
}
