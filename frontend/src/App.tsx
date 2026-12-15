import { Suspense, lazy, useEffect, useRef, useState } from 'react';
import * as Tooltip from '@radix-ui/react-tooltip';
import { InspectorPanel } from './components/InspectorPanel';
import { ProjectManagerModal } from './components/ProjectManagerModal';
import { ResourceSettingsModal } from './components/ResourceSettingsModal';
import { DiagnosticsDrawer } from './components/shell/DiagnosticsDrawer';
import { NavRail, type ActiveTab } from './components/shell/NavRail';
import { TopHeader } from './components/shell/TopHeader';
import { TimelineBar } from './components/TimelineBar';
import { AppDialogs } from './components/ui/AppDialogs';
import { Toaster } from './components/ui/Toaster';
import { VsmCanvas } from './components/VsmCanvas';
import { useUiStore } from './store/useUiStore';
import { useVsmStore } from './store/useVsmStore';

const InfoFlowPanel = lazy(() =>
  import('./components/InfoFlowPanel').then((m) => ({ default: m.InfoFlowPanel })),
);
const YamazumiChart = lazy(() =>
  import('./components/YamazumiChart').then((m) => ({ default: m.YamazumiChart })),
);
const ComparePanel = lazy(() =>
  import('./components/ComparePanel').then((m) => ({ default: m.ComparePanel })),
);
const SimulationPanel = lazy(() =>
  import('./components/SimulationPanel').then((m) => ({ default: m.SimulationPanel })),
);
const ResiliencePanel = lazy(() =>
  import('./components/ResiliencePanel').then((m) => ({ default: m.ResiliencePanel })),
);

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('canvas');
  const [showResourceModal, setShowResourceModal] = useState(false);
  const [showProjectManager, setShowProjectManager] = useState(false);
  const jsonInputRef = useRef<HTMLInputElement>(null);
  const excelInputRef = useRef<HTMLInputElement>(null);

  const init = useVsmStore((s) => s.init);
  const projects = useVsmStore((s) => s.projects);
  const loading = useVsmStore((s) => s.loading);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const dirty = useVsmStore((s) => s.dirty);
  const saveCurrentAlternative = useVsmStore((s) => s.saveCurrentAlternative);
  const importGraphJson = useVsmStore((s) => s.importGraphJson);
  const importExcelFile = useVsmStore((s) => s.importExcelFile);

  const pushToast = useUiStore((s) => s.pushToast);
  const openUnsavedGuard = useUiStore((s) => s.openUnsavedGuard);
  const toggleDiagnostics = useUiStore((s) => s.toggleDiagnostics);
  const setDiagnosticsOpen = useUiStore((s) => s.setDiagnosticsOpen);
  const setShortcutsHelpOpen = useUiStore((s) => s.setShortcutsHelpOpen);
  const setPaletteOpen = useUiStore((s) => s.setPaletteOpen);

  useEffect(() => {
    void init();
  }, [init]);

  useEffect(() => {
    if (!loading && projects.length === 0) {
      setShowProjectManager(true);
    }
  }, [loading, projects.length]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
        e.preventDefault();
        if (currentAlternative) {
          void saveCurrentAlternative();
        }
        return;
      }

      const target = e.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable)
      ) {
        return;
      }

      if (e.key === '?' && !e.ctrlKey && !e.metaKey) {
        e.preventDefault();
        setShortcutsHelpOpen(true);
      } else if (e.key.toLowerCase() === 'd' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        e.preventDefault();
        toggleDiagnostics();
      } else if (e.key === 'Escape') {
        setDiagnosticsOpen(false);
        setShortcutsHelpOpen(false);
        setPaletteOpen(false);
      }
    };

    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [
    currentAlternative,
    saveCurrentAlternative,
    toggleDiagnostics,
    setDiagnosticsOpen,
    setShortcutsHelpOpen,
    setPaletteOpen,
  ]);

  useEffect(() => {
    if (!dirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = '';
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [dirty]);

  const handleJsonUpload = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      try {
        const parsed = JSON.parse(String(reader.result));
        if (!(parsed.graph && Array.isArray(parsed.graph.nodes)) && !Array.isArray(parsed.nodes)) {
          pushToast('JSON 格式不正确：需要包含 graph.nodes 或 nodes 字段。', 'error');
          return;
        }
        if (useVsmStore.getState().dirty) {
          const choice = await openUnsavedGuard({ actionLabel: '导入方案 JSON' });
          if (choice === 'cancel') return;
          if (choice === 'save') {
            await saveCurrentAlternative();
            if (useVsmStore.getState().dirty) return;
          }
        }
        if (parsed.graph && Array.isArray(parsed.graph.nodes)) {
          importGraphJson(parsed);
        } else {
          importGraphJson({ graph: parsed });
        }
      } catch {
        pushToast('无法解析 JSON 文件。', 'error');
      }
    };
    reader.readAsText(file);
    e.target.value = '';
  };

  const handleExcelUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    await importExcelFile(file);
    e.target.value = '';
  };

  return (
    <Tooltip.Provider delayDuration={180}>
      <div className="app-shell-v2">
        <NavRail
          activeTab={activeTab}
          onSelectTab={setActiveTab}
          onOpenProjects={() => setShowProjectManager(true)}
          onOpenResources={() => setShowResourceModal(true)}
        />

        <div className="app-main-col">
          <TopHeader
            activeTab={activeTab}
            onOpenProjects={() => setShowProjectManager(true)}
            onTriggerJsonImport={() => jsonInputRef.current?.click()}
            onTriggerExcelImport={() => excelInputRef.current?.click()}
          />

          <main className="workspace-main">
            {activeTab === 'canvas' && (
              <div className="canvas-workspace">
                <div className="canvas-row">
                  <VsmCanvas />
                  <InspectorPanel />
                </div>
                <TimelineBar />
              </div>
            )}
            {activeTab !== 'canvas' && (
              <Suspense fallback={<div className="panel-loading-fallback">正在加载分析面板...</div>}>
                {activeTab === 'infoflow' && <InfoFlowPanel />}
                {activeTab === 'yamazumi' && <YamazumiChart />}
                {activeTab === 'compare' && <ComparePanel />}
                {activeTab === 'simulation' && <SimulationPanel />}
                {activeTab === 'resilience' && <ResiliencePanel />}
              </Suspense>
            )}
          </main>
        </div>

        <DiagnosticsDrawer />
        <Toaster />
        <AppDialogs />

        <input
          ref={jsonInputRef}
          type="file"
          accept=".json"
          style={{ display: 'none' }}
          onChange={handleJsonUpload}
        />
        <input
          ref={excelInputRef}
          type="file"
          accept=".xlsx"
          style={{ display: 'none' }}
          onChange={(e) => void handleExcelUpload(e)}
        />

        {showResourceModal && <ResourceSettingsModal onClose={() => setShowResourceModal(false)} />}
        <ProjectManagerModal
          open={showProjectManager}
          onClose={() => setShowProjectManager(false)}
        />
      </div>
    </Tooltip.Provider>
  );
}

export default App;
