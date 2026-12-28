import { Suspense, lazy, useEffect, useRef, useState } from 'react';
import * as Tooltip from '@radix-ui/react-tooltip';
import { FolderOpen, Layers, Smartphone, Sparkles, Upload } from 'lucide-react';
import { FieldChecklistDrawer } from './components/FieldChecklistDrawer';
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
const FlowDiagnosticsPanel = lazy(() =>
  import('./components/FlowDiagnosticsPanel').then((m) => ({
    default: m.FlowDiagnosticsPanel,
  })),
);

export function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>('canvas');
  const [showResourceModal, setShowResourceModal] = useState(false);
  const [showProjectManager, setShowProjectManager] = useState(false);
  const jsonInputRef = useRef<HTMLInputElement>(null);
  const excelInputRef = useRef<HTMLInputElement>(null);
  const fieldInputRef = useRef<HTMLInputElement>(null);

  const init = useVsmStore((s) => s.init);
  const projects = useVsmStore((s) => s.projects);
  const loading = useVsmStore((s) => s.loading);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const dirty = useVsmStore((s) => s.dirty);
  const saveCurrentAlternative = useVsmStore((s) => s.saveCurrentAlternative);
  const importGraphJson = useVsmStore((s) => s.importGraphJson);
  const importProjectJson = useVsmStore((s) => s.importProjectJson);
  const createSimvsmExampleProject = useVsmStore((s) => s.createSimvsmExampleProject);
  const importExcelFile = useVsmStore((s) => s.importExcelFile);
  const importFieldCaptureFile = useVsmStore((s) => s.importFieldCaptureFile);

  const pushToast = useUiStore((s) => s.pushToast);
  const openUnsavedGuard = useUiStore((s) => s.openUnsavedGuard);
  const toggleDiagnostics = useUiStore((s) => s.toggleDiagnostics);
  const setDiagnosticsOpen = useUiStore((s) => s.setDiagnosticsOpen);
  const setFieldChecklistOpen = useUiStore((s) => s.setFieldChecklistOpen);
  const setShortcutsHelpOpen = useUiStore((s) => s.setShortcutsHelpOpen);
  const setPaletteOpen = useUiStore((s) => s.setPaletteOpen);
  const toggleTimeline = useUiStore((s) => s.toggleTimeline);

  useEffect(() => {
    void init();
  }, [init]);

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
      } else if (e.key.toLowerCase() === 't' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
        e.preventDefault();
        toggleTimeline();
      } else if (e.key === 'Escape') {
        setDiagnosticsOpen(false);
        setFieldChecklistOpen(false);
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
    toggleTimeline,
    setDiagnosticsOpen,
    setFieldChecklistOpen,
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
        if (parsed.project && Array.isArray(parsed.alternatives)) {
          await importProjectJson(parsed);
          return;
        }
        if (!(parsed.graph && Array.isArray(parsed.graph.nodes)) && !Array.isArray(parsed.nodes)) {
          pushToast('JSON 格式不正确：需要包含 project.alternatives、graph.nodes 或 nodes 字段。', 'error');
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

  const handleFieldCaptureUpload = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    await importFieldCaptureFile(file, false);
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
            onTriggerFieldImport={() => fieldInputRef.current?.click()}
          />

          <main className="workspace-main">
            {!loading && projects.length === 0 ? (
              <div className="empty-workspace-wrap">
                <div className="empty-workspace-card">
                  <div className="empty-workspace-icon">
                    <Layers size={28} />
                  </div>
                  <h2>欢迎使用 CHAGE and ASKA 价值流分析平台</h2>
                  <p>
                    当前工作区还没有项目。你可以新建价值流项目、导入已有的 `.vsmproj.json` 项目包，或直接加载标准示例案例体验分析与仿真。
                  </p>
                  <div className="empty-workspace-actions">
                    <button
                      type="button"
                      className="hdr-btn-primary"
                      onClick={() => setShowProjectManager(true)}
                    >
                      <FolderOpen size={15} /> 新建项目
                    </button>
                    <button
                      type="button"
                      className="hdr-btn"
                      onClick={() => jsonInputRef.current?.click()}
                    >
                      <Upload size={15} /> 导入项目文件
                    </button>
                    <button
                      type="button"
                      className="hdr-btn"
                      onClick={() => fieldInputRef.current?.click()}
                    >
                      <Smartphone size={15} /> 导入现场采集包
                    </button>
                    <button
                      type="button"
                      className="hdr-btn"
                      onClick={() => void createSimvsmExampleProject()}
                    >
                      <Sparkles size={15} /> 打开示例案例
                    </button>
                  </div>
                </div>
              </div>
            ) : (
              <>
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
                  <Suspense
                    fallback={
                      <div className="panel-skeleton-shell">
                        <div className="vsm-skeleton" style={{ width: '32%', height: 22 }} />
                        <div className="vsm-skeleton" style={{ width: '100%', height: 180 }} />
                        <div className="vsm-skeleton" style={{ width: '100%', height: 220 }} />
                      </div>
                    }
                  >
                    {activeTab === 'infoflow' && <InfoFlowPanel />}
                    {activeTab === 'yamazumi' && <YamazumiChart />}
                    {activeTab === 'compare' && (
                      <ComparePanel onSwitchedToCanvas={() => setActiveTab('canvas')} />
                    )}
                    {activeTab === 'simulation' && <SimulationPanel />}
                    {activeTab === 'resilience' && <ResiliencePanel />}
                    {activeTab === 'flow_diagnostics' && (
                      <FlowDiagnosticsPanel
                        onLocateNode={() => {
                          setActiveTab('canvas');
                        }}
                      />
                    )}
                  </Suspense>
                )}
              </>
            )}
          </main>
        </div>

        <DiagnosticsDrawer
          onOpenFlowDiagnostics={() => {
            setDiagnosticsOpen(false);
            setActiveTab('flow_diagnostics');
          }}
        />
        <FieldChecklistDrawer />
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
        <input
          ref={fieldInputRef}
          type="file"
          accept=".zip,.json,.vsmfield.zip,.vsmfield.json"
          style={{ display: 'none' }}
          onChange={(e) => void handleFieldCaptureUpload(e)}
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
