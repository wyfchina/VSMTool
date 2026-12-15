import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ClipboardEdit,
  Clock,
  FolderPlus,
  Hand,
  Layers,
  Plus,
  RefreshCw,
  Save,
  Trash2,
  Users,
  ZoomIn,
  ZoomOut,
} from 'lucide-react';
import { useVsmStore } from '../store/useVsmStore';
import type {
  Vsm4Attribute,
  Vsm4Column,
  Vsm4DiagramModel,
  Vsm4Frequency,
  Vsm4Lane,
  Vsm4LaneGroup,
  Vsm4Link,
  Vsm4RecordingType,
} from '../types/vsm';
import { Vsm4MatrixDialog } from './Vsm4MatrixDialog';
import { Vsm4GroupSidebar, Vsm4ObjectSidebar } from './Vsm4Sidebars';

const FREQ_ORDER: Vsm4Frequency[] = ['n', 'b', '-', 'a', 'h', 'd', 'w'];
const FREQ_LABELS: Record<Vsm4Frequency, string> = {
  n: 'n (未定义)',
  b: 'b (按订单/需求)',
  '-': '- (每次工序执行)',
  a: 'a (每单一次)',
  h: 'h (每小时)',
  d: 'd (每日)',
  w: 'w (每周)',
};

const REC_ORDER: Vsm4RecordingType[] = ['n', 'm', 'a', 's', 'd'];
const REC_LABELS: Record<Vsm4RecordingType, string> = {
  n: 'n (未定义)',
  m: 'm (人工 manual)',
  a: 'a (模拟 analog)',
  s: 's (自动 automatic)',
  d: 'd (数字 digital)',
};

const DEFAULT_LANE_GROUPS: Vsm4LaneGroup[] = [
  { id: 'storage', name: '存储介质', color: '#cbd5e1', line_style: 'solid', connector_shape: 'dot' },
  { id: 'usage', name: '信息用途', color: '#cbd5e1', line_style: 'dashed', connector_shape: 'dot' },
];

const ATTR_WIDTH = 34; // 单个 KPI 竖向轨道宽度(px)
const LANE_ROW_H = 30; // 单条泳道高度(px)
const LANE_GAP = 5; // 同组泳道间距(px)
const GROUP_GAP = 18; // 分组间距(px)
const HEADER_ARROW_H = 22; // 顶部箭头区高度(px)

type DragConnectPayload =
  | { kind: 'from_attr'; nodeId: string; attrKey: string }
  | { kind: 'from_lane'; laneId: string };

function nextInCycle<T>(arr: readonly T[], current: T): T {
  const idx = arr.indexOf(current);
  return arr[(idx + 1) % arr.length];
}

function resolveLaneGroups(model: Vsm4DiagramModel | null): Vsm4LaneGroup[] {
  const base =
    model?.lane_groups && model.lane_groups.length > 0
      ? model.lane_groups.map((g) => ({ connector_shape: 'dot' as const, ...g }))
      : DEFAULT_LANE_GROUPS.map((g) => ({ ...g }));
  const seen = new Set(base.map((g) => g.id));
  for (const ln of model?.lanes ?? []) {
    if (!seen.has(ln.group)) {
      seen.add(ln.group);
      base.push({
        id: ln.group,
        name: ln.group === 'usage' ? '信息用途' : ln.group === 'storage' ? '存储介质' : ln.group,
        color: '#cbd5e1',
        line_style: ln.group === 'usage' ? 'dashed' : 'solid',
        connector_shape: 'dot',
      });
    }
  }
  return base;
}

export function InfoFlowPanel() {
  const scrollRef = useRef<HTMLDivElement>(null);
  const dragPayloadRef = useRef<DragConnectPayload | null>(null);

  const activeAlternativeId = useVsmStore((s) => s.currentAlternative?.id);
  const vsm4Data = useVsmStore((s) => s.vsm4Data);
  const vsm4Dirty = useVsmStore((s) => s.vsm4Dirty);
  const vsm4Loading = useVsmStore((s) => s.vsm4Loading);
  const loadVsm4 = useVsmStore((s) => s.loadVsm4);
  const setVsm4Model = useVsmStore((s) => s.setVsm4Model);
  const saveVsm4 = useVsmStore((s) => s.saveVsm4);

  const [collapsedCols, setCollapsedCols] = useState<Record<string, boolean>>({});
  const [selectedColId, setSelectedColId] = useState<string | null>(null);
  const [selectedGroupId, setSelectedGroupId] = useState<string | null>(null);
  const [matrixLaneId, setMatrixLaneId] = useState<string | null>(null);

  const [zoom, setZoom] = useState(1.0);
  const [panMode, setPanMode] = useState(false);
  const [selectedLinkIds, setSelectedLinkIds] = useState<string[]>([]);
  const [marquee, setMarquee] = useState<{
    x1: number;
    y1: number;
    x2: number;
    y2: number;
  } | null>(null);

  const [addingMode, setAddingMode] = useState<'none' | 'lane' | 'group'>('none');
  const [newLaneName, setNewLaneName] = useState('');
  const [newLaneGroup, setNewLaneGroup] = useState('storage');
  const [newLaneWaste, setNewLaneWaste] = useState(false);
  const [newGroupName, setNewGroupName] = useState('');
  const [newGroupStyle, setNewGroupStyle] = useState<'solid' | 'dashed'>('solid');

  useEffect(() => {
    if (activeAlternativeId) {
      void loadVsm4(activeAlternativeId);
    }
    setSelectedColId(null);
    setSelectedGroupId(null);
    setMatrixLaneId(null);
    setSelectedLinkIds([]);
  }, [activeAlternativeId, loadVsm4]);

  const model = vsm4Data?.model ?? null;
  const summary = vsm4Data?.summary ?? null;

  const laneGroups = useMemo(() => resolveLaneGroups(model), [model]);

  const {
    groupedSections,
    orderedLanes,
    laneYCenters,
    totalTrackHeight,
    groupStyleMap,
    groupShapeMap,
  } = useMemo(() => {
    const lanes = model?.lanes ?? [];
    const centers = new Map<string, number>();
    const styleMap = new Map<string, 'solid' | 'dashed'>();
    const shapeMap = new Map<string, 'dot' | 'square' | 'diamond'>();
    laneGroups.forEach((g) => {
      styleMap.set(g.id, g.line_style);
      shapeMap.set(g.id, g.connector_shape ?? 'dot');
    });

    const sections: { group: Vsm4LaneGroup; lanes: Vsm4Lane[]; marginTop: number }[] = [];
    const flat: Vsm4Lane[] = [];
    let y = HEADER_ARROW_H + 4;

    laneGroups.forEach((grp) => {
      const grpLanes = lanes.filter((l) => l.group === grp.id);
      if (grpLanes.length === 0) return;
      const marginTop = sections.length === 0 ? HEADER_ARROW_H + 4 : GROUP_GAP;
      sections.push({ group: grp, lanes: grpLanes, marginTop });
      grpLanes.forEach((lane, i) => {
        flat.push(lane);
        centers.set(lane.id, y + LANE_ROW_H / 2);
        y += LANE_ROW_H + (i < grpLanes.length - 1 ? LANE_GAP : 0);
      });
      y += GROUP_GAP;
    });

    const finalHeight =
      sections.length > 0 ? Math.max(y - GROUP_GAP + 10, HEADER_ARROW_H + 40) : HEADER_ARROW_H + 40;

    return {
      groupedSections: sections,
      orderedLanes: flat,
      laneYCenters: centers,
      totalTrackHeight: finalHeight,
      groupStyleMap: styleMap,
      groupShapeMap: shapeMap,
    };
  }, [model?.lanes, laneGroups]);

  const updateModel = useCallback(
    (updater: (prev: Vsm4DiagramModel) => Vsm4DiagramModel) => {
      if (!model) return;
      const prevWithGroups: Vsm4DiagramModel = {
        ...model,
        lane_groups: laneGroups,
      };
      setVsm4Model(updater(prevWithGroups));
    },
    [model, laneGroups, setVsm4Model],
  );

  const deleteSelectedLinks = useCallback(() => {
    if (selectedLinkIds.length === 0) return;
    const drop = new Set(selectedLinkIds);
    updateModel((prev) => ({
      ...prev,
      links: prev.links.filter((l) => !drop.has(l.id)),
    }));
    setSelectedLinkIds([]);
  }, [selectedLinkIds, updateModel]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (selectedLinkIds.length === 0) return;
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
      if (e.key === 'Delete' || e.key === 'Backspace') {
        e.preventDefault();
        deleteSelectedLinks();
      } else if (e.key === 'Escape') {
        setSelectedLinkIds([]);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [selectedLinkIds.length, deleteSelectedLinks]);

  const addDirectedLink = (
    nodeId: string,
    attrKey: string,
    laneId: string,
    direction: 'input' | 'output',
  ) => {
    updateModel((prev) => {
      const exists = prev.links.some(
        (l) =>
          l.node_id === nodeId &&
          l.attr_key === attrKey &&
          l.lane_id === laneId &&
          l.direction === direction,
      );
      if (exists) return prev;
      const lane = prev.lanes.find((l) => l.id === laneId);
      const laneStyle = groupStyleMap.get(lane?.group ?? 'storage') ?? 'solid';
      return {
        ...prev,
        links: [
          ...prev.links,
          {
            id: `v4_${Date.now()}_${direction}_${Math.random().toString(36).slice(2, 6)}`,
            node_id: nodeId,
            attr_key: attrKey,
            lane_id: laneId,
            direction,
            style: laneStyle,
            description: '',
          },
        ],
      };
    });
  };

  const handleCycleFrequency = (nodeId: string, attrKey: string) => {
    updateModel((prev) => ({
      ...prev,
      columns: prev.columns.map((col) =>
        col.node_id !== nodeId
          ? col
          : {
              ...col,
              attributes: col.attributes.map((attr) =>
                attr.key !== attrKey
                  ? attr
                  : { ...attr, frequency: nextInCycle(FREQ_ORDER, attr.frequency) },
              ),
            },
      ),
    }));
  };

  const handleCycleRecording = (nodeId: string, attrKey: string) => {
    updateModel((prev) => ({
      ...prev,
      columns: prev.columns.map((col) =>
        col.node_id !== nodeId
          ? col
          : {
              ...col,
              attributes: col.attributes.map((attr) =>
                attr.key !== attrKey
                  ? attr
                  : { ...attr, recording_type: nextInCycle(REC_ORDER, attr.recording_type) },
              ),
            },
      ),
    }));
  };

  const handleActualValueChange = (nodeId: string, attrKey: string, value: string) => {
    updateModel((prev) => ({
      ...prev,
      columns: prev.columns.map((col) =>
        col.node_id !== nodeId
          ? col
          : {
              ...col,
              attributes: col.attributes.map((attr) =>
                attr.key !== attrKey ? attr : { ...attr, actual_value: value },
              ),
            },
      ),
    }));
  };

  const handleCommentChange = (nodeId: string, comment: string) => {
    updateModel((prev) => ({
      ...prev,
      columns: prev.columns.map((col) =>
        col.node_id !== nodeId ? col : { ...col, comment },
      ),
    }));
  };

  const handleCellClick = (
    e: React.MouseEvent<HTMLButtonElement>,
    nodeId: string,
    attrKey: string,
    laneId: string,
  ) => {
    if (!model) return;
    const cellLinks = model.links.filter(
      (l) => l.node_id === nodeId && l.attr_key === attrKey && l.lane_id === laneId,
    );
    if (e.ctrlKey || e.metaKey) {
      if (cellLinks.length === 0) return;
      const cellIds = cellLinks.map((l) => l.id);
      setSelectedLinkIds((prev) => {
        const prevSet = new Set(prev);
        const allSelected = cellIds.every((id) => prevSet.has(id));
        if (allSelected) {
          return prev.filter((id) => !cellIds.includes(id));
        }
        return Array.from(new Set([...prev, ...cellIds]));
      });
      return;
    }

    setSelectedLinkIds([]);
    updateModel((prev) => {
      const targetLane = prev.lanes.find((l) => l.id === laneId);
      const laneStyle: 'solid' | 'dashed' =
        groupStyleMap.get(targetLane?.group ?? 'storage') ?? 'solid';
      const matching = prev.links.filter(
        (l) => l.node_id === nodeId && l.attr_key === attrKey && l.lane_id === laneId,
      );
      const hasIn = matching.some((l) => l.direction === 'input');
      const hasOut = matching.some((l) => l.direction === 'output');
      const others = prev.links.filter(
        (l) => !(l.node_id === nodeId && l.attr_key === attrKey && l.lane_id === laneId),
      );
      const mkId = (dir: string) =>
        `v4_${Date.now()}_${dir}_${Math.random().toString(36).slice(2, 6)}`;

      if (!hasIn && !hasOut) {
        return {
          ...prev,
          links: [
            ...others,
            {
              id: mkId('in'),
              node_id: nodeId,
              attr_key: attrKey,
              lane_id: laneId,
              direction: 'input',
              style: laneStyle,
              description: '',
            },
          ],
        };
      }
      if (hasIn && !hasOut) {
        return {
          ...prev,
          links: [
            ...others,
            {
              id: mkId('out'),
              node_id: nodeId,
              attr_key: attrKey,
              lane_id: laneId,
              direction: 'output',
              style: laneStyle,
              description: matching[0]?.description ?? '',
            },
          ],
        };
      }
      if (!hasIn && hasOut) {
        return {
          ...prev,
          links: [
            ...others,
            ...matching.map((l) => ({ ...l, style: laneStyle })),
            {
              id: mkId('in'),
              node_id: nodeId,
              attr_key: attrKey,
              lane_id: laneId,
              direction: 'input',
              style: laneStyle,
              description: '',
            },
          ],
        };
      }
      return { ...prev, links: others };
    });
  };

  const handleMatrixWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      const delta = e.deltaY < 0 ? 0.1 : -0.1;
      setZoom((z) => Math.round(Math.min(1.6, Math.max(0.5, z + delta)) * 10) / 10);
    }
  };

  const handleMatrixMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    const scroller = scrollRef.current;
    if (!scroller) return;

    // Shift + 左键拖拽：框选批量选中连线
    if (e.shiftKey && e.button === 0) {
      e.preventDefault();
      const x1 = e.clientX;
      const y1 = e.clientY;
      setMarquee({ x1, y1, x2: x1, y2: y1 });

      const onMove = (ev: MouseEvent) => {
        setMarquee({ x1, y1, x2: ev.clientX, y2: ev.clientY });
      };
      const onUp = (ev: MouseEvent) => {
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
        const minX = Math.min(x1, ev.clientX);
        const maxX = Math.max(x1, ev.clientX);
        const minY = Math.min(y1, ev.clientY);
        const maxY = Math.max(y1, ev.clientY);
        setMarquee(null);

        if (maxX - minX < 6 && maxY - minY < 6) return;
        const hits: string[] = [];
        const cells = scroller.querySelectorAll<HTMLElement>('[data-vsm4-cell]');
        cells.forEach((cell) => {
          const r = cell.getBoundingClientRect();
          const overlaps = r.right >= minX && r.left <= maxX && r.bottom >= minY && r.top <= maxY;
          if (overlaps) {
            const ids = cell.getAttribute('data-vsm4-link-ids');
            if (ids) {
              hits.push(...ids.split(',').filter(Boolean));
            }
          }
        });
        if (hits.length > 0) {
          setSelectedLinkIds(Array.from(new Set(hits)));
        }
      };
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
      return;
    }

    // 中键拖拽 或 开启「抓手平移」模式左键拖拽：平移画布
    const shouldPan =
      e.button === 1 ||
      (panMode &&
        e.button === 0 &&
        !(e.target as HTMLElement).closest('button,input,select,textarea'));
    if (shouldPan) {
      e.preventDefault();
      const startX = e.clientX;
      const startY = e.clientY;
      const startLeft = scroller.scrollLeft;
      const startTop = scroller.scrollTop;
      const onMove = (ev: MouseEvent) => {
        scroller.scrollLeft = startLeft - (ev.clientX - startX);
        scroller.scrollTop = startTop - (ev.clientY - startY);
      };
      const onUp = () => {
        window.removeEventListener('mousemove', onMove);
        window.removeEventListener('mouseup', onUp);
      };
      window.addEventListener('mousemove', onMove);
      window.addEventListener('mouseup', onUp);
    }
  };

  const handleAddLane = () => {
    const trimmed = newLaneName.trim();
    if (!trimmed) return;
    const style = groupStyleMap.get(newLaneGroup) ?? 'solid';
    const lane: Vsm4Lane = {
      id: `lane_custom_${Date.now().toString(36)}`,
      group: newLaneGroup,
      name: trimmed,
      description: '',
      color: newLaneWaste ? '#a63a2a' : style === 'dashed' ? '#e59a24' : '#ffffff',
      is_analog_waste: style === 'solid' ? newLaneWaste : false,
    };
    updateModel((prev) => ({
      ...prev,
      lanes: [...prev.lanes, lane],
    }));
    setNewLaneName('');
    setNewLaneWaste(false);
    setAddingMode('none');
  };

  const handleAddGroup = () => {
    const trimmed = newGroupName.trim();
    if (!trimmed) return;
    const gid = `grp_${Date.now().toString(36)}`;
    const newGrp: Vsm4LaneGroup = {
      id: gid,
      name: trimmed,
      color: '#cbd5e1',
      line_style: newGroupStyle,
      connector_shape: 'dot',
    };
    const seedLane: Vsm4Lane = {
      id: `lane_${Date.now().toString(36)}`,
      group: gid,
      name: `${trimmed}-默认项`,
      description: '',
      color: newGroupStyle === 'dashed' ? '#e59a24' : '#ffffff',
      is_analog_waste: false,
    };
    updateModel((prev) => ({
      ...prev,
      lane_groups: [...(prev.lane_groups ?? laneGroups), newGrp],
      lanes: [...prev.lanes, seedLane],
    }));
    setNewGroupName('');
    setAddingMode('none');
    setSelectedColId(null);
    setSelectedGroupId(gid);
  };

  const handleUpdateColumn = (updated: Vsm4Column) => {
    updateModel((prev) => ({
      ...prev,
      columns: prev.columns.map((c) => (c.node_id === updated.node_id ? updated : c)),
    }));
  };

  const handleDeleteAttrLinks = (nodeId: string, attrKey: string) => {
    updateModel((prev) => ({
      ...prev,
      links: prev.links.filter((l) => !(l.node_id === nodeId && l.attr_key === attrKey)),
    }));
  };

  const handleUpdateGroup = (updated: Vsm4LaneGroup) => {
    updateModel((prev) => {
      const grpLanes = new Set(prev.lanes.filter((l) => l.group === updated.id).map((l) => l.id));
      return {
        ...prev,
        lane_groups: (prev.lane_groups ?? laneGroups).map((g) =>
          g.id === updated.id ? updated : g,
        ),
        links: prev.links.map((lk) =>
          grpLanes.has(lk.lane_id) ? { ...lk, style: updated.line_style } : lk,
        ),
      };
    });
  };

  const handleMoveGroup = (groupId: string, dir: -1 | 1) => {
    updateModel((prev) => {
      const cur = [...(prev.lane_groups ?? laneGroups)];
      const idx = cur.findIndex((g) => g.id === groupId);
      const target = idx + dir;
      if (idx < 0 || target < 0 || target >= cur.length) return prev;
      const [moved] = cur.splice(idx, 1);
      cur.splice(target, 0, moved);
      return { ...prev, lane_groups: cur };
    });
  };

  const handleDeleteGroup = (groupId: string) => {
    updateModel((prev) => {
      const curGroups = prev.lane_groups ?? laneGroups;
      if (curGroups.length <= 1) return prev;
      const dropLaneIds = new Set(prev.lanes.filter((l) => l.group === groupId).map((l) => l.id));
      return {
        ...prev,
        lane_groups: curGroups.filter((g) => g.id !== groupId),
        lanes: prev.lanes.filter((l) => l.group !== groupId),
        links: prev.links.filter((lk) => !dropLaneIds.has(lk.lane_id)),
      };
    });
    if (selectedGroupId === groupId) setSelectedGroupId(null);
  };

  const handleReorderGroupLanes = (groupId: string, reordered: Vsm4Lane[]) => {
    updateModel((prev) => {
      const others = prev.lanes.filter((l) => l.group !== groupId);
      return { ...prev, lanes: [...others, ...reordered] };
    });
  };

  const handleUpdateLane = (laneId: string, patch: Partial<Vsm4Lane>) => {
    updateModel((prev) => ({
      ...prev,
      lanes: prev.lanes.map((l) => (l.id === laneId ? { ...l, ...patch } : l)),
    }));
  };

  const handleDeleteLane = (laneId: string) => {
    updateModel((prev) => {
      const target = prev.lanes.find((l) => l.id === laneId);
      if (!target) return prev;
      const sameGroupCount = prev.lanes.filter((l) => l.group === target.group).length;
      if (sameGroupCount <= 1) return prev;
      return {
        ...prev,
        lanes: prev.lanes.filter((l) => l.id !== laneId),
        links: prev.links.filter((lk) => lk.lane_id !== laneId),
      };
    });
  };

  const handleAddLaneToGroup = (lane: Vsm4Lane) => {
    updateModel((prev) => ({
      ...prev,
      lanes: [...prev.lanes, lane],
    }));
  };

  const handleApplyMatrix = (nextLanes: Vsm4Lane[], nextLinks: Vsm4Link[]) => {
    updateModel((prev) => ({
      ...prev,
      lanes: nextLanes,
      links: nextLinks,
    }));
  };

  if (vsm4Loading && !model) {
    return (
      <div className="vsm4-panel">
        <div className="panel-empty">正在加载 VSM 4.0 信息流矩阵...</div>
      </div>
    );
  }

  if (!model || !summary) {
    return (
      <div className="vsm4-panel">
        <div className="panel-empty">当前方案暂无 VSM 4.0 数据，请点击同步。</div>
      </div>
    );
  }

  const activeCol = selectedColId
    ? model.columns.find((c) => c.node_id === selectedColId) ?? null
    : null;
  const activeGroup = selectedGroupId
    ? laneGroups.find((g) => g.id === selectedGroupId) ?? null
    : null;
  const singleSelectedLink =
    selectedLinkIds.length === 1
      ? model.links.find((l) => l.id === selectedLinkIds[0]) ?? null
      : null;
  const selectedLinkSet = new Set(selectedLinkIds);

  return (
    <div className="vsm4-panel">
      {/* 顶部工具栏与指标摘要 */}
      <div className="vsm4-toolbar">
        <div className="vsm4-summary-cards">
          <div className="vsm4-stat">
            <span>数字成熟度</span>
            <strong className={summary.digital_maturity_pct >= 60 ? 'is-good' : 'is-warn'}>
              {summary.digital_maturity_pct.toFixed(1)}%
            </strong>
          </div>
          <div className="vsm4-stat">
            <span>纸面/人工浪费点</span>
            <strong className={summary.analog_waste_count > 0 ? 'is-bad' : 'is-good'}>
              {summary.analog_waste_count} 项 ({summary.analog_waste_pct.toFixed(1)}%)
            </strong>
          </div>
          <div className="vsm4-stat">
            <span>已记录 KPI</span>
            <strong>
              {summary.recorded_kpis} / {summary.total_kpis}
            </strong>
          </div>
          <div className="vsm4-stat">
            <span>数字化 / 手工</span>
            <strong>
              {summary.digital_kpis} / {summary.manual_kpis}
            </strong>
          </div>
        </div>

        <div className="vsm4-actions">
          <div className="vsm4-zoom-ctrl" title="Ctrl+滚轮缩放 · 中键或抓手平移 · Shift+拖拽框选 · Del删除所选">
            <button
              type="button"
              className={`vsm4-tool-icon ${panMode ? 'is-active' : ''}`}
              onClick={() => setPanMode((p) => !p)}
              title="切换抓手平移模式（或直接按住鼠标中键平移）"
            >
              <Hand size={13} />
            </button>
            <button
              type="button"
              className="vsm4-tool-icon"
              onClick={() => setZoom((z) => Math.max(0.5, Math.round((z - 0.1) * 10) / 10))}
              title="缩小"
            >
              <ZoomOut size={13} />
            </button>
            <button
              type="button"
              className="vsm4-zoom-label"
              onClick={() => setZoom(1.0)}
              title="重置缩放 100%"
            >
              {Math.round(zoom * 100)}%
            </button>
            <button
              type="button"
              className="vsm4-tool-icon"
              onClick={() => setZoom((z) => Math.min(1.6, Math.round((z + 0.1) * 10) / 10))}
              title="放大"
            >
              <ZoomIn size={13} />
            </button>
          </div>

          <button
            type="button"
            className="btn-secondary"
            onClick={() => void loadVsm4()}
            disabled={vsm4Loading}
            title="从主画布重新同步全部对象列（按画布 X/Y 坐标排序）"
          >
            <RefreshCw size={14} /> 同步主画布
          </button>
          <button
            type="button"
            className={vsm4Dirty ? 'btn-primary' : 'btn-secondary'}
            onClick={() => void saveVsm4()}
            disabled={vsm4Loading}
          >
            <Save size={14} /> {vsm4Dirty ? '保存信息流 *' : '已保存'}
          </button>
        </div>
      </div>

      {/* 选中连线批量操作 / 描述编辑条 */}
      {selectedLinkIds.length > 0 && (
        <div className="vsm4-link-bar">
          <span>
            已选中 <strong>{selectedLinkIds.length}</strong> 条连线（按 <kbd>Del</kbd> 删除）
          </span>
          {singleSelectedLink && (
            <input
              type="text"
              className="vsm4-link-desc-input"
              placeholder="输入该条信息流连线说明（如：每班人工导入系统）..."
              value={singleSelectedLink.description ?? ''}
              onChange={(e) => {
                const val = e.target.value;
                updateModel((prev) => ({
                  ...prev,
                  links: prev.links.map((l) =>
                    l.id === singleSelectedLink.id ? { ...l, description: val } : l,
                  ),
                }));
              }}
            />
          )}
          <div className="vsm4-link-bar-btns">
            <button type="button" className="btn-danger-outline" onClick={deleteSelectedLinks}>
              <Trash2 size={12} /> 删除所选
            </button>
            <button
              type="button"
              className="btn-secondary"
              onClick={() => setSelectedLinkIds([])}
            >
              取消选择
            </button>
          </div>
        </div>
      )}

      {/* 风险诊断提示 */}
      {summary.risk_findings.length > 0 && (
        <div className="vsm4-findings">
          <AlertTriangle size={14} className="vsm4-finding-icon" />
          <div className="vsm4-finding-list">
            {summary.risk_findings.map((finding, idx) => (
              <span key={idx} className="vsm4-finding-pill">
                {finding}
              </span>
            ))}
          </div>
        </div>
      )}

      {/* 主工作区：矩阵 + 可选右侧编辑侧栏 */}
      <div className="vsm4-workspace-row">
        <div
          ref={scrollRef}
          className={`vsm4-matrix-scroll ${panMode ? 'is-pan-cursor' : ''}`}
          onWheel={handleMatrixWheel}
          onMouseDown={handleMatrixMouseDown}
        >
          <div
            className="vsm4-matrix-layout"
            style={{ zoom } as React.CSSProperties}
          >
            {/* 左侧：符号说明 + 动态分组与泳道 + 新增按钮 */}
            <div className="vsm4-left-rail">
              <div className="vsm4-meta-legend-spacer">
                <div className="vsm4-meta-row-label" title="采集频率 (n/b/-/a/h/d/w)">
                  <Activity size={13} /> <span>频率</span>
                </div>
                <div className="vsm4-meta-row-label" title="记录方式 (n/m/a/s/d)">
                  <ClipboardEdit size={13} /> <span>方式</span>
                </div>
                <div className="vsm4-meta-row-label" title="实测现状值">
                  <Clock size={13} /> <span>实测</span>
                </div>
              </div>

              <div className="vsm4-lanes-header" style={{ height: totalTrackHeight }}>
                {groupedSections.map(({ group, lanes: grpLanes, marginTop }) => {
                  const isGrpSelected = selectedGroupId === group.id;
                  return (
                    <div
                      key={group.id}
                      className="vsm4-lane-group"
                      style={{ marginTop }}
                    >
                      <button
                        type="button"
                        className={`vsm4-group-badge is-clickable ${isGrpSelected ? 'is-selected' : ''}`}
                        style={{ backgroundColor: group.color }}
                        onClick={() => {
                          setSelectedColId(null);
                          setSelectedGroupId(isGrpSelected ? null : group.id);
                        }}
                        title={`点击管理分组「${group.name}」与组内泳道`}
                      >
                        {group.name}
                      </button>
                      <div className="vsm4-lane-labels">
                        {grpLanes.map((lane, idx) => (
                          <div
                            key={lane.id}
                            draggable
                            onDragStart={() => {
                              dragPayloadRef.current = { kind: 'from_lane', laneId: lane.id };
                            }}
                            onDragOver={(e) => e.preventDefault()}
                            onDrop={() => {
                              const payload = dragPayloadRef.current;
                              dragPayloadRef.current = null;
                              if (payload?.kind === 'from_attr') {
                                addDirectedLink(payload.nodeId, payload.attrKey, lane.id, 'output');
                              }
                            }}
                            className={`vsm4-lane-label is-clickable ${
                              lane.is_analog_waste ? 'is-waste' : ''
                            } ${group.line_style === 'dashed' ? 'is-usage' : ''}`}
                            style={{
                              height: LANE_ROW_H,
                              marginBottom: idx < grpLanes.length - 1 ? LANE_GAP : 0,
                              backgroundColor: lane.is_analog_waste ? '#a82c20' : lane.color,
                            }}
                            onClick={() => setMatrixLaneId(lane.id)}
                            title={`${lane.name}${lane.description ? `（${lane.description}）` : ''} · 点击进入矩阵模式 / 拖拽至属性建立读取连线`}
                          >
                            <span className="vsm4-lane-title">{lane.name}</span>
                            {grpLanes.length > 1 && (
                              <button
                                type="button"
                                className="vsm4-lane-del"
                                onClick={(e) => {
                                  e.stopPropagation();
                                  handleDeleteLane(lane.id);
                                }}
                                title="删除该泳道"
                              >
                                <Trash2 size={11} />
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>

              <div className="vsm4-add-lane-box">
                {addingMode === 'none' ? (
                  <div className="vsm4-add-btn-pair">
                    <button
                      type="button"
                      className="btn-secondary vsm4-add-lane-btn"
                      onClick={() => {
                        setNewLaneGroup(laneGroups[0]?.id ?? 'storage');
                        setAddingMode('lane');
                      }}
                    >
                      <Plus size={13} /> 泳道
                    </button>
                    <button
                      type="button"
                      className="btn-secondary vsm4-add-lane-btn"
                      onClick={() => setAddingMode('group')}
                    >
                      <FolderPlus size={13} /> 分组
                    </button>
                  </div>
                ) : addingMode === 'lane' ? (
                  <div className="vsm4-add-lane-form">
                    <input
                      type="text"
                      placeholder="泳道名称 (如 MES/WMS)"
                      value={newLaneName}
                      onChange={(e) => setNewLaneName(e.target.value)}
                    />
                    <div className="vsm4-add-lane-row">
                      <select
                        value={newLaneGroup}
                        onChange={(e) => setNewLaneGroup(e.target.value)}
                      >
                        {laneGroups.map((g) => (
                          <option key={g.id} value={g.id}>
                            {g.name}
                          </option>
                        ))}
                      </select>
                      {(groupStyleMap.get(newLaneGroup) ?? 'solid') === 'solid' && (
                        <label className="vsm4-waste-check">
                          <input
                            type="checkbox"
                            checked={newLaneWaste}
                            onChange={(e) => setNewLaneWaste(e.target.checked)}
                          />
                          人工浪费
                        </label>
                      )}
                    </div>
                    <div className="vsm4-add-lane-row">
                      <button type="button" className="btn-primary" onClick={handleAddLane}>
                        添加
                      </button>
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => setAddingMode('none')}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                ) : (
                  <div className="vsm4-add-lane-form">
                    <input
                      type="text"
                      placeholder="新分组名 (如 质量体系)"
                      value={newGroupName}
                      onChange={(e) => setNewGroupName(e.target.value)}
                    />
                    <select
                      value={newGroupStyle}
                      onChange={(e) =>
                        setNewGroupStyle(e.target.value as 'solid' | 'dashed')
                      }
                    >
                      <option value="solid">实线 (介质类)</option>
                      <option value="dashed">虚线 (用途类)</option>
                    </select>
                    <div className="vsm4-add-lane-row">
                      <button type="button" className="btn-primary" onClick={handleAddGroup}>
                        添加分组
                      </button>
                      <button
                        type="button"
                        className="btn-secondary"
                        onClick={() => setAddingMode('none')}
                      >
                        取消
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>

            {/* 右侧：与主画布同步的节点列 */}
            <div className="vsm4-columns-wrap">
              <div
                className="vsm4-lane-stripes"
                style={{ height: totalTrackHeight }}
                aria-hidden="true"
              >
                {orderedLanes.map((lane) => {
                  const centerY = laneYCenters.get(lane.id) ?? 0;
                  return (
                    <div
                      key={lane.id}
                      className={`vsm4-lane-stripe ${lane.is_analog_waste ? 'is-waste' : ''}`}
                      style={{
                        top: centerY - LANE_ROW_H / 2,
                        height: LANE_ROW_H,
                      }}
                    />
                  );
                })}
              </div>

              {model.columns.length === 0 ? (
                <div className="panel-empty">主画布中尚未添加工序或库存节点</div>
              ) : (
                model.columns.map((col) => {
                  const isCollapsed = !!collapsedCols[col.node_id];
                  const visibleAttrs = col.attributes.filter((a) => !a.hidden);
                  const colLinksCount = model.links.filter((l) => l.node_id === col.node_id).length;
                  const colWidth = isCollapsed ? 126 : Math.max(visibleAttrs.length * ATTR_WIDTH, 118);
                  const isColSelected = selectedColId === col.node_id;

                  return (
                    <div
                      key={col.node_id}
                      className={`vsm4-column ${isColSelected ? 'is-selected' : ''}`}
                      style={{ width: colWidth }}
                    >
                      {/* 列头：点击打开对象属性侧栏 */}
                      <div
                        className="vsm4-col-header is-clickable"
                        onClick={() => {
                          setSelectedGroupId(null);
                          setSelectedColId(isColSelected ? null : col.node_id);
                        }}
                        title="点击编辑该对象的人员/班次与属性列表（增删改排隐）"
                      >
                        <div className="vsm4-col-title-row">
                          <button
                            type="button"
                            className="vsm4-collapse-btn"
                            onClick={(e) => {
                              e.stopPropagation();
                              setCollapsedCols((prev) => ({
                                ...prev,
                                [col.node_id]: !prev[col.node_id],
                              }));
                            }}
                            title={isCollapsed ? '展开该节点所有 KPI' : '折叠隐藏全部属性轨'}
                          >
                            {isCollapsed ? '+' : '−'}
                          </button>
                          <span className="vsm4-col-title" title={col.label}>
                            {col.label}
                          </span>
                        </div>
                        <div className="vsm4-col-sub">
                          {col.node_type === 'process' || col.node_type === 'assembly_process' ? (
                            <>
                              <span>
                                <Users size={11} /> {col.operators}
                              </span>
                              <span>
                                {col.node_type === 'assembly_process' ? '组装 · ' : ''}班次 {col.shifts}
                              </span>
                            </>
                          ) : col.node_type === 'lead_process' ? (
                            <>
                              <span>
                                <Clock size={11} /> 通过段
                              </span>
                              <span>班次 {col.shifts}</span>
                            </>
                          ) : (
                            <span>
                              <Layers size={11} />{' '}
                              {col.node_type === 'supermarket'
                                ? '超市缓存'
                                : col.node_type === 'fifo_lane'
                                  ? 'FIFO 通道'
                                  : '库存缓冲'}
                            </span>
                          )}
                        </div>
                      </div>

                      {isCollapsed ? (
                        <div
                          className="vsm4-collapsed-body"
                          onClick={() =>
                            setCollapsedCols((prev) => ({ ...prev, [col.node_id]: false }))
                          }
                          title="点击展开该对象全部信息流属性"
                        >
                          <span className="vsm4-collapsed-badge">已折叠</span>
                          <strong>{visibleAttrs.length} 项 KPI</strong>
                          <small>{colLinksCount} 条信息流</small>
                        </div>
                      ) : visibleAttrs.length === 0 ? (
                        <div
                          className="vsm4-all-hidden-hint"
                          style={{ height: totalTrackHeight + 120 }}
                          onClick={() => {
                            setSelectedGroupId(null);
                            setSelectedColId(col.node_id);
                          }}
                        >
                          已隐藏全部属性
                          <small>点击管理</small>
                        </div>
                      ) : (
                        <>
                          {/* KPI 元数据矩阵 + 垂直名称（支持拖拽连线） */}
                          <div className="vsm4-attr-headers">
                            {visibleAttrs.map((attr: Vsm4Attribute) => (
                              <div
                                key={attr.key}
                                className="vsm4-attr-head-col"
                                style={{ width: ATTR_WIDTH }}
                              >
                                <button
                                  type="button"
                                  className="vsm4-meta-cell is-clickable"
                                  onClick={() => handleCycleFrequency(col.node_id, attr.key)}
                                  title={`采集频率: ${FREQ_LABELS[attr.frequency]} (点击切换)`}
                                >
                                  {attr.frequency}
                                </button>
                                <button
                                  type="button"
                                  className={`vsm4-meta-cell is-clickable rec-${attr.recording_type}`}
                                  onClick={() => handleCycleRecording(col.node_id, attr.key)}
                                  title={`记录方式: ${REC_LABELS[attr.recording_type]} (点击切换)`}
                                >
                                  {attr.recording_type}
                                </button>
                                <input
                                  type="text"
                                  className="vsm4-meta-val-input"
                                  value={attr.actual_value}
                                  onChange={(e) =>
                                    handleActualValueChange(col.node_id, attr.key, e.target.value)
                                  }
                                  title={`${attr.label} 实测值`}
                                />
                                <div
                                  className="vsm4-attr-vert-name is-draggable"
                                  draggable
                                  onDragStart={() => {
                                    dragPayloadRef.current = {
                                      kind: 'from_attr',
                                      nodeId: col.node_id,
                                      attrKey: attr.key,
                                    };
                                  }}
                                  onDragOver={(e) => e.preventDefault()}
                                  onDrop={() => {
                                    const payload = dragPayloadRef.current;
                                    dragPayloadRef.current = null;
                                    if (payload?.kind === 'from_lane') {
                                      addDirectedLink(
                                        col.node_id,
                                        attr.key,
                                        payload.laneId,
                                        'input',
                                      );
                                    }
                                  }}
                                  title={`${attr.label}${attr.label_en ? ` (${attr.label_en})` : ''} · 拖拽到下方泳道可建立输出连线`}
                                >
                                  <span>{attr.label}</span>
                                </div>
                              </div>
                            ))}
                          </div>

                          {/* 垂直连线轨道 + 可点击/Ctrl多选/拖拽交点 */}
                          <div className="vsm4-tracks-row" style={{ height: totalTrackHeight }}>
                            {visibleAttrs.map((attr) => {
                              const laneGroupLookup = new Map(
                                model.lanes.map((ln) => [ln.id, ln.group]),
                              );
                              const attrLinks = model.links.filter(
                                (l) => l.node_id === col.node_id && l.attr_key === attr.key,
                              );
                              const linkedItems = attrLinks
                                .map((l) => {
                                  const y = laneYCenters.get(l.lane_id);
                                  const grpId = laneGroupLookup.get(l.lane_id) ?? 'storage';
                                  const lineStyle = groupStyleMap.get(grpId) ?? 'solid';
                                  const shape = groupShapeMap.get(grpId) ?? 'dot';
                                  return { link: l, y, lineStyle, shape };
                                })
                                .filter(
                                  (
                                    item,
                                  ): item is {
                                    link: (typeof attrLinks)[number];
                                    y: number;
                                    lineStyle: 'solid' | 'dashed';
                                    shape: 'dot' | 'square' | 'diamond';
                                  } => item.y !== undefined,
                                );

                              const inItems = linkedItems.filter(
                                (i) => i.link.direction === 'input',
                              );
                              const outItems = linkedItems.filter(
                                (i) => i.link.direction === 'output',
                              );
                              const hasIn = inItems.length > 0;
                              const hasOut = outItems.length > 0;
                              const cx = ATTR_WIDTH / 2;
                              const inX = hasIn && hasOut ? cx - 4 : cx;
                              const outX = hasIn && hasOut ? cx + 4 : cx;

                              const renderDirSegments = (
                                items: typeof linkedItems,
                                x: number,
                                dir: 'input' | 'output',
                              ) => {
                                if (items.length === 0) return null;
                                const sorted = [...items].sort((a, b) => a.y - b.y);
                                let prevY = dir === 'input' ? 12 : 8;
                                const anySelected = items.some((i) => selectedLinkSet.has(i.link.id));
                                return (
                                  <>
                                    {dir === 'input' ? (
                                      <polygon
                                        points={`${x},5 ${x - 5},14 ${x + 5},14`}
                                        fill={anySelected ? '#2563eb' : '#0f172a'}
                                      />
                                    ) : (
                                      <polygon
                                        points={`${x},17 ${x - 5},8 ${x + 5},8`}
                                        fill={anySelected ? '#2563eb' : '#0f172a'}
                                      />
                                    )}
                                    {sorted.map((item) => {
                                      const segStart = prevY;
                                      prevY = item.y;
                                      const isSel = selectedLinkSet.has(item.link.id);
                                      const strokeColor = isSel ? '#2563eb' : '#0f172a';
                                      return (
                                        <g key={item.link.id}>
                                          <line
                                            x1={x}
                                            y1={segStart}
                                            x2={x}
                                            y2={item.y}
                                            stroke={strokeColor}
                                            strokeWidth={isSel ? 2.4 : 1.6}
                                            strokeDasharray={
                                              item.lineStyle === 'dashed' ? '5 4' : undefined
                                            }
                                          />
                                          {item.shape === 'square' ? (
                                            <rect
                                              x={x - 4}
                                              y={item.y - 4}
                                              width={8}
                                              height={8}
                                              rx={1}
                                              fill={strokeColor}
                                            />
                                          ) : item.shape === 'diamond' ? (
                                            <polygon
                                              points={`${x},${item.y - 5} ${x + 5},${item.y} ${x},${item.y + 5} ${x - 5},${item.y}`}
                                              fill={strokeColor}
                                            />
                                          ) : (
                                            <circle cx={x} cy={item.y} r={4.2} fill={strokeColor} />
                                          )}
                                          {item.link.description ? (
                                            <circle
                                              cx={x + 6}
                                              cy={item.y - 5}
                                              r={2.2}
                                              fill="#0284c7"
                                            />
                                          ) : null}
                                        </g>
                                      );
                                    })}
                                  </>
                                );
                              };

                              return (
                                <div
                                  key={attr.key}
                                  className="vsm4-attr-track"
                                  style={{ width: ATTR_WIDTH, height: totalTrackHeight }}
                                >
                                  <svg
                                    width={ATTR_WIDTH}
                                    height={totalTrackHeight}
                                    className="vsm4-track-svg"
                                  >
                                    {renderDirSegments(inItems, inX, 'input')}
                                    {renderDirSegments(outItems, outX, 'output')}
                                  </svg>

                                  {orderedLanes.map((lane) => {
                                    const centerY = laneYCenters.get(lane.id) ?? 0;
                                    const cellLinks = attrLinks.filter(
                                      (l) => l.lane_id === lane.id,
                                    );
                                    const cellIn = cellLinks.some((l) => l.direction === 'input');
                                    const cellOut = cellLinks.some(
                                      (l) => l.direction === 'output',
                                    );
                                    const cellSel = cellLinks.some((l) => selectedLinkSet.has(l.id));
                                    const descNote = cellLinks
                                      .map((l) => l.description)
                                      .filter(Boolean)
                                      .join('；');
                                    const stateLabel =
                                      cellIn && cellOut
                                        ? '双向 ▲▼'
                                        : cellIn
                                          ? '读取 ▲'
                                          : cellOut
                                            ? '输出 ▼'
                                            : '未关联，点击添加';
                                    const lineKind =
                                      (groupStyleMap.get(lane.group) ?? 'solid') === 'solid'
                                        ? '实线-介质'
                                        : '虚线-用途';
                                    return (
                                      <button
                                        key={lane.id}
                                        type="button"
                                        data-vsm4-cell="1"
                                        data-vsm4-link-ids={cellLinks.map((l) => l.id).join(',')}
                                        draggable
                                        onDragStart={() => {
                                          dragPayloadRef.current = {
                                            kind: 'from_lane',
                                            laneId: lane.id,
                                          };
                                        }}
                                        onDragOver={(e) => e.preventDefault()}
                                        onDrop={() => {
                                          const payload = dragPayloadRef.current;
                                          dragPayloadRef.current = null;
                                          if (payload?.kind === 'from_attr') {
                                            addDirectedLink(
                                              payload.nodeId,
                                              payload.attrKey,
                                              lane.id,
                                              'output',
                                            );
                                          }
                                        }}
                                        className={`vsm4-cell-hitbox ${
                                          cellLinks.length > 0 ? 'is-linked' : ''
                                        } ${cellSel ? 'is-cell-selected' : ''}`}
                                        style={{
                                          top: centerY - LANE_ROW_H / 2,
                                          height: LANE_ROW_H,
                                          width: ATTR_WIDTH,
                                        }}
                                        onClick={(e) =>
                                          handleCellClick(e, col.node_id, attr.key, lane.id)
                                        }
                                        title={`${col.label} · ${attr.label} ↔ ${lane.name} [${stateLabel} · ${lineKind}]${
                                          descNote ? ` · 说明：${descNote}` : ''
                                        }（Ctrl+点击多选）`}
                                      />
                                    );
                                  })}
                                </div>
                              );
                            })}
                          </div>
                        </>
                      )}

                      {/* 底部节点改善备注 */}
                      <div className="vsm4-col-comment">
                        <input
                          type="text"
                          placeholder="节点数据痛点/改善备注..."
                          value={col.comment}
                          onChange={(e) => handleCommentChange(col.node_id, e.target.value)}
                        />
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </div>
        </div>

        {activeCol && (
          <Vsm4ObjectSidebar
            column={activeCol}
            onChangeColumn={handleUpdateColumn}
            onDeleteAttrLinks={handleDeleteAttrLinks}
            onClose={() => setSelectedColId(null)}
          />
        )}

        {activeGroup && (
          <Vsm4GroupSidebar
            group={activeGroup}
            allGroups={laneGroups}
            lanes={model.lanes}
            onUpdateGroup={handleUpdateGroup}
            onMoveGroup={handleMoveGroup}
            onDeleteGroup={handleDeleteGroup}
            onReorderGroupLanes={handleReorderGroupLanes}
            onUpdateLane={handleUpdateLane}
            onDeleteLane={handleDeleteLane}
            onAddLaneToGroup={handleAddLaneToGroup}
            onClose={() => setSelectedGroupId(null)}
          />
        )}
      </div>

      {marquee && (
        <div
          className="vsm4-marquee-box"
          style={{
            left: Math.min(marquee.x1, marquee.x2),
            top: Math.min(marquee.y1, marquee.y2),
            width: Math.abs(marquee.x2 - marquee.x1),
            height: Math.abs(marquee.y2 - marquee.y1),
          }}
        />
      )}

      <Vsm4MatrixDialog
        open={matrixLaneId !== null}
        initialLaneId={matrixLaneId}
        model={model}
        laneGroups={laneGroups}
        onApply={handleApplyMatrix}
        onClose={() => setMatrixLaneId(null)}
      />

      {/* 底部编码图例 */}
      <div className="vsm4-footer-legend">
        <span>
          <CheckCircle2 size={12} /> 频率编码：n 未定义 · b 按订单/需求 · - 每次工序执行 · a 每单一次 · h 每小时 · d 每日 · w 每周
        </span>
        <span>
          记录方式：n 未定义 · m 人工(manual) · a 模拟(analog) · s 自动(automatic) · d 数字(digital) · Ctrl+滚轮缩放 · Shift+拖拽框选 · Del批删
        </span>
      </div>
    </div>
  );
}
