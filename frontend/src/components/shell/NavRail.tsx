import * as Tooltip from '@radix-ui/react-tooltip';
import {
  Activity,
  BarChart3,
  CalendarClock,
  FolderOpen,
  Gauge,
  GitCompare,
  Keyboard,
  Layers,
  Network,
  ShieldAlert,
} from 'lucide-react';
import { useUiStore } from '../../store/useUiStore';

export type ActiveTab =
  | 'canvas'
  | 'yamazumi'
  | 'infoflow'
  | 'compare'
  | 'simulation'
  | 'resilience'
  | 'flow_diagnostics';

interface NavRailProps {
  activeTab: ActiveTab;
  onSelectTab: (tab: ActiveTab) => void;
  onOpenProjects: () => void;
  onOpenResources: () => void;
}

const MODULES: Array<{ id: ActiveTab; label: string; icon: typeof Layers }> = [
  { id: 'canvas', label: '价值流画布', icon: Layers },
  { id: 'yamazumi', label: '节拍山积图', icon: BarChart3 },
  { id: 'infoflow', label: '信息流图 (VSM 4.0)', icon: Network },
  { id: 'compare', label: '多方案对比', icon: GitCompare },
  { id: 'simulation', label: '离散仿真 (DES)', icon: Activity },
  { id: 'resilience', label: '韧性扰动', icon: ShieldAlert },
  { id: 'flow_diagnostics', label: '流动诊断', icon: Gauge },
];

function RailTooltipButton({
  label,
  active,
  onClick,
  children,
}: {
  label: string;
  active?: boolean;
  onClick: () => void;
  children: React.ReactNode;
}) {
  return (
    <Tooltip.Root>
      <Tooltip.Trigger asChild>
        <button
          type="button"
          className={`rail-btn ${active ? 'is-active' : ''}`}
          onClick={onClick}
          aria-label={label}
        >
          {children}
        </button>
      </Tooltip.Trigger>
      <Tooltip.Portal>
        <Tooltip.Content className="rdx-tooltip" side="right" sideOffset={8}>
          {label}
          <Tooltip.Arrow fill="#0f172a" />
        </Tooltip.Content>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

export function NavRail({
  activeTab,
  onSelectTab,
  onOpenProjects,
  onOpenResources,
}: NavRailProps) {
  const setShortcutsHelpOpen = useUiStore((s) => s.setShortcutsHelpOpen);

  return (
    <nav className="nav-rail" aria-label="主模块导航">
      <button
        type="button"
        className="nav-brand-mark"
        onClick={() => onSelectTab('canvas')}
        title="CHAGE and ASKA"
      >
        V
      </button>

      <div className="nav-rail-group">
        {MODULES.map((mod) => {
          const Icon = mod.icon;
          return (
            <RailTooltipButton
              key={mod.id}
              label={mod.label}
              active={activeTab === mod.id}
              onClick={() => onSelectTab(mod.id)}
            >
              <Icon size={20} strokeWidth={1.85} />
            </RailTooltipButton>
          );
        })}
      </div>

      <div className="nav-rail-spacer" />

      <div className="nav-rail-group">
        <RailTooltipButton label="项目管理器" onClick={onOpenProjects}>
          <FolderOpen size={19} strokeWidth={1.85} />
        </RailTooltipButton>
        <RailTooltipButton label="资源设置（班次日历与产品族）" onClick={onOpenResources}>
          <CalendarClock size={19} strokeWidth={1.85} />
        </RailTooltipButton>
        <RailTooltipButton label="快捷键帮助 (?)" onClick={() => setShortcutsHelpOpen(true)}>
          <Keyboard size={19} strokeWidth={1.85} />
        </RailTooltipButton>
      </div>
    </nav>
  );
}
