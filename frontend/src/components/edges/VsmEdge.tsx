import {
  BaseEdge,
  EdgeLabelRenderer,
  useInternalNode,
  type Edge,
  type EdgeProps,
} from '@xyflow/react';
import { useVsmStore } from '../../store/useVsmStore';
import type { FlowKind, VsmEdgeData } from '../../types/vsm';
import { buildLightningPath, computeSimVsmEdgeGeometry } from '../../utils/edgeGeometry';

export const FLOW_STYLE_META: Record<
  FlowKind,
  { label: string; color: string; strokeDasharray?: string; strokeWidth: number; isInfo: boolean }
> = {
  push: {
    label: '推式物料流',
    color: '#3f3f46',
    strokeDasharray: '10 4',
    strokeWidth: 2.5,
    isInfo: false,
  },
  pull: {
    label: '拉式物料流',
    color: '#059669',
    strokeWidth: 2.5,
    isInfo: false,
  },
  fifo: {
    label: 'FIFO 通道',
    color: '#0284c7',
    strokeWidth: 3,
    isInfo: false,
  },
  transport: {
    label: '外部运输',
    color: '#57534e',
    strokeWidth: 2.5,
    isInfo: false,
  },
  info_electronic: {
    label: '电子信息流',
    color: '#3b82f6',
    strokeWidth: 1.8,
    isInfo: true,
  },
  info_manual: {
    label: '人工/看板信息流',
    color: '#2563eb',
    strokeDasharray: '6 4',
    strokeWidth: 1.8,
    isInfo: true,
  },
};

export function VsmEdge({
  id,
  source,
  target,
  sourceX,
  sourceY,
  targetX,
  targetY,
  data,
  selected,
}: EdgeProps<Edge<VsmEdgeData>>) {
  const sourceNode = useInternalNode(source);
  const targetNode = useInternalNode(target);
  const allEdges = useVsmStore((s) => s.edges);
  const allNodes = useVsmStore((s) => s.nodes);
  const highlightedEdgeId = useVsmStore((s) => s.highlightedEdgeId);
  const isSpliceTarget = highlightedEdgeId === id;

  const kind: FlowKind = data?.flowKind ?? 'push';
  const meta = FLOW_STYLE_META[kind] ?? FLOW_STYLE_META.push;

  let sx = sourceX;
  let sy = sourceY;
  let tx = targetX;
  let ty = targetY;
  let angleDeg = 0;
  let labelX = (sourceX + targetX) / 2;
  let labelY = (sourceY + targetY) / 2;

  if (sourceNode && targetNode) {
    let fanIndex = 0;
    let fanTotal = 1;
    if (meta.isInfo && sourceNode.type === 'control') {
      const nodeX = new Map(allNodes.map((n) => [n.id, n.position.x]));
      const siblings = allEdges
        .filter((e) => {
          const k = (e.data?.flowKind ?? 'push') as FlowKind;
          return e.source === source && (FLOW_STYLE_META[k]?.isInfo ?? false);
        })
        .filter((e) => {
          const tn = allNodes.find((n) => n.id === e.target);
          return tn ? tn.position.y > sourceNode.internals.positionAbsolute.y + 45 : true;
        })
        .sort((a, b) => (nodeX.get(a.target) ?? 0) - (nodeX.get(b.target) ?? 0));

      const idx = siblings.findIndex((e) => e.id === id);
      if (idx >= 0) {
        fanIndex = idx;
        fanTotal = siblings.length;
      }
    }

    const geom = computeSimVsmEdgeGeometry(sourceNode, targetNode, meta.isInfo, fanIndex, fanTotal);
    sx = geom.sx;
    sy = geom.sy;
    tx = geom.tx;
    ty = geom.ty;
    angleDeg = geom.angleDeg;
    labelX = geom.labelX;
    labelY = geom.labelY;
  }

  const edgePath =
    kind === 'info_electronic'
      ? buildLightningPath(sx, sy, tx, ty)
      : `M ${sx.toFixed(1)} ${sy.toFixed(1)} L ${tx.toFixed(1)} ${ty.toFixed(1)}`;

  const displayLabel =
    data?.label ||
    (kind === 'transport' && data?.transitDays ? `在途 ${data.transitDays}天` : '');

  const len = Math.hypot(tx - sx, ty - sy);
  const rotateLabel = meta.isInfo && Math.abs(angleDeg) > 12 && len > 110;

  return (
    <>
      {isSpliceTarget && (
        <path
          d={edgePath}
          fill="none"
          stroke="rgba(37, 99, 235, 0.28)"
          strokeWidth={13}
          strokeLinecap="round"
        />
      )}
      <BaseEdge
        id={id}
        path={edgePath}
        style={{
          stroke: isSpliceTarget ? '#2563eb' : selected ? '#ef4444' : meta.color,
          strokeWidth: isSpliceTarget ? meta.strokeWidth + 2.5 : selected ? meta.strokeWidth + 1.2 : meta.strokeWidth,
          strokeDasharray: meta.strokeDasharray,
        }}
        markerEnd={selected ? 'url(#arrow-selected)' : `url(#arrow-${kind})`}
      />
      {(displayLabel || isSpliceTarget) && (
        <EdgeLabelRenderer>
          <div
            style={{
              position: 'absolute',
              transform: rotateLabel && !isSpliceTarget
                ? `translate(-50%, -50%) translate(${labelX}px,${labelY}px) rotate(${angleDeg.toFixed(1)}deg) translateY(-10px)`
                : `translate(-50%, -50%) translate(${labelX}px,${labelY}px)`,
              pointerEvents: 'all',
            }}
            className={`vsm-edge-label ${meta.isInfo ? 'is-info' : ''} ${
              rotateLabel ? 'is-along-line' : ''
            } ${selected ? 'is-selected' : ''} ${isSpliceTarget ? 'is-splice-hint' : ''}`}
          >
            {isSpliceTarget ? '松开鼠标插入此连线' : displayLabel}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
}

export const vsmEdgeTypes = {
  vsmEdge: VsmEdge,
};
