import { useState } from 'react';
import { Eye, RotateCcw } from 'lucide-react';
import type { InputSnapshotBrief } from '../types/vsm';
import { SnapshotGraphModal } from './SnapshotGraphModal';

interface InputSnapshotBarProps {
  /** 历史记录关联的输入快照；老记录没有快照时为 null/undefined。 */
  snapshot?: InputSnapshotBrief | null;
  /** 按当时输入重跑（由面板接到 store 动作上）。 */
  onRerun: () => Promise<void> | void;
  rerunLabel?: string;
}

/**
 * 历史结果上的"本结果基于何版本输入"信息条：
 * 显示输入版本与是否已与当前画布不同，并提供查看当时图谱 / 按当时输入重跑。
 */
export function InputSnapshotBar({ snapshot, onRerun, rerunLabel = '按当时输入重跑' }: InputSnapshotBarProps) {
  const [previewId, setPreviewId] = useState<string | null>(null);
  const [rerunning, setRerunning] = useState(false);

  if (!snapshot) {
    return (
      <div className="snapshot-bar">
        <span
          className="vsm-badge badge-muted"
          title="该记录生成于输入快照功能之前，未保存当时的输入版本"
        >
          无输入快照
        </span>
        <span className="snapshot-bar-note">此记录未保存当时的输入版本，仅作结果展示，不能按当时输入重跑。</span>
      </div>
    );
  }

  const changed = snapshot.graph_changed;

  return (
    <div className="snapshot-bar">
      <span
        className={`vsm-badge ${changed ? 'badge-warn' : 'badge-muted'}`}
        title={
          changed
            ? '当前画布图谱已与该结果生成时的输入不同，此结果基于旧输入'
            : '当前画布图谱与该结果生成时的输入一致'
        }
      >
        {changed ? '基于旧输入' : '与当前画布一致'}
      </span>
      <span
        className="snapshot-bar-meta"
        title={`输入版本 ${snapshot.input_hash} · 图谱哈希 ${snapshot.graph_hash}`}
      >
        输入版本 {snapshot.input_hash.slice(0, 8)} · {snapshot.node_count} 节点 / {snapshot.edge_count} 连线 /{' '}
        {snapshot.product_count} 产品 · {new Date(snapshot.created_at).toLocaleString()}
      </span>
      <button
        type="button"
        className="btn-secondary snapshot-bar-btn"
        onClick={() => setPreviewId(snapshot.id)}
      >
        <Eye size={12} /> 查看当时图谱
      </button>
      <button
        type="button"
        className="btn-secondary snapshot-bar-btn"
        disabled={rerunning}
        title="不读取当前画布，按该结果生成时的输入原样重跑"
        onClick={async () => {
          setRerunning(true);
          try {
            await onRerun();
          } finally {
            setRerunning(false);
          }
        }}
      >
        <RotateCcw size={12} /> {rerunning ? '重跑中...' : rerunLabel}
      </button>
      {previewId && <SnapshotGraphModal snapshotId={previewId} onClose={() => setPreviewId(null)} />}
    </div>
  );
}
