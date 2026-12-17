import { useState } from 'react';
import {
  ArrowDown,
  ArrowUp,
  ChevronLeft,
  Download,
  EyeOff,
} from 'lucide-react';
import { KIND_META, formatCardSummary } from '../lib/cardMeta';
import type { FieldCard, FieldCardKind, FieldSession } from '../types';

interface WalkViewProps {
  session: FieldSession;
  activeBranch: string;
  online: boolean;
  onBackHome: () => void;
  onUpdateSession: (patch: Partial<FieldSession>) => void;
  onToggleConfidential: () => void;
  onSelectBranch: (branch: string) => void;
  onAddBranch: () => void;
  onSetMergeTarget: (tailCardId: string, targetCardId?: string) => void;
  onOpenCard: (cardId: string) => void;
  onMoveCard: (cardId: string, dir: -1 | 1) => void;
  onAddCard: (kind: FieldCardKind) => void;
  onOpenExport: () => void;
}

const DOCK_ITEMS: Array<{ kind: FieldCardKind; label: string; primary?: boolean }> = [
  { kind: 'process', label: '+ 工序', primary: true },
  { kind: 'inventory', label: '+ 库存' },
  { kind: 'supermarket', label: '+ 超市' },
  { kind: 'transport', label: '+ 搬运' },
  { kind: 'observation', label: '+ 异常' },
];

export function WalkView({
  session,
  activeBranch,
  online,
  onBackHome,
  onUpdateSession,
  onToggleConfidential,
  onSelectBranch,
  onAddBranch,
  onSetMergeTarget,
  onOpenCard,
  onMoveCard,
  onAddCard,
  onOpenExport,
}: WalkViewProps) {
  const [metaOpen, setMetaOpen] = useState(false);

  const branchCards = session.cards.filter((c) => c.branch === activeBranch);
  const mainProcesses = session.cards.filter(
    (c) => c.branch === '主线' && c.kind === 'process',
  );
  const branchTail: FieldCard | null =
    branchCards.length > 0 ? branchCards[branchCards.length - 1] : null;

  return (
    <>
      <header className="mf-topbar">
        <button
          type="button"
          className="mf-icon-btn"
          aria-label="返回调研列表"
          onClick={onBackHome}
        >
          <ChevronLeft size={16} />
        </button>
        <span className="mf-brand-mark">V</span>
        <button
          type="button"
          className="mf-topbar-title-wrap"
          onClick={() => setMetaOpen((v) => !v)}
          title="点击展开或收起调研信息"
        >
          <span className="mf-topbar-title">{session.title || '未命名调研'}</span>
          <span className="mf-topbar-sub">
            <span className={`mf-net-dot ${online ? '' : 'is-offline'}`} />
            <span>{session.factoryName || '点击补充厂区/产品族'}</span>
          </span>
        </button>
        <button
          type="button"
          className={`mf-btn ${session.confidentialMode ? 'is-warn-soft' : ''}`}
          onClick={onToggleConfidential}
        >
          <EyeOff size={13} />
          <span>{session.confidentialMode ? '保密:开' : '保密:关'}</span>
        </button>
        <button type="button" className="mf-btn is-primary" onClick={onOpenExport}>
          <Download size={13} />
          <span>导出</span>
        </button>
      </header>

      {session.confidentialMode && (
        <div className="mf-banner is-warn">
          <span>已开启保密厂区模式：拍照与录音已隐藏，导出包将自动剥离附件。</span>
        </div>
      )}

      {metaOpen && (
        <section className="mf-meta-panel" aria-label="调研基本背景">
          <label className="mf-field is-full">
            <span className="mf-field-label">调研名称</span>
            <input
              type="text"
              className="mf-input"
              value={session.title}
              onChange={(e) => onUpdateSession({ title: e.target.value })}
            />
          </label>
          <label className="mf-field">
            <span className="mf-field-label">工厂 / 车间</span>
            <input
              type="text"
              className="mf-input"
              placeholder="如：二号总装车间"
              value={session.factoryName}
              onChange={(e) => onUpdateSession({ factoryName: e.target.value })}
            />
          </label>
          <label className="mf-field">
            <span className="mf-field-label">代表产品族</span>
            <input
              type="text"
              className="mf-input"
              placeholder="如：减速箱壳体"
              value={session.productFamily}
              onChange={(e) => onUpdateSession({ productFamily: e.target.value })}
            />
          </label>
          <label className="mf-field is-full">
            <span className="mf-field-label">现场全局备忘</span>
            <textarea
              className="mf-textarea"
              placeholder="记录班次、异常背景、待找谁核实数据…"
              value={session.globalNotes}
              onChange={(e) => onUpdateSession({ globalNotes: e.target.value })}
            />
          </label>
        </section>
      )}

      <div className="mf-branch-bar">
        {session.branches.map((b) => {
          const count = session.cards.filter((c) => c.branch === b).length;
          return (
            <button
              key={b}
              type="button"
              className={`mf-branch-pill ${activeBranch === b ? 'is-active' : ''}`}
              onClick={() => onSelectBranch(b)}
            >
              {b} ({count})
            </button>
          );
        })}
        <button type="button" className="mf-branch-pill is-dashed" onClick={onAddBranch}>
          + 支线
        </button>
      </div>

      {activeBranch !== '主线' && branchTail && (
        <div className="mf-merge-bar">
          <span style={{ fontWeight: 600, flexShrink: 0 }}>汇入主线：</span>
          <select
            className="mf-select"
            value={branchTail.mergeIntoCardId ?? ''}
            onChange={(e) => onSetMergeTarget(branchTail.id, e.target.value || undefined)}
          >
            <option value="">自动汇入主线末道工序</option>
            {mainProcesses.map((mp) => (
              <option key={mp.id} value={mp.id}>
                {mp.name || '未命名工序'}
              </option>
            ))}
          </select>
        </div>
      )}

      <div className="mf-scroll-body">
        {branchCards.length === 0 ? (
          <div className="mf-empty-box">
            当前「{activeBranch}」还没有卡片。
            <br />
            点击底部「+ 工序」「+ 库存」按钮开始边走边记。
          </div>
        ) : (
          branchCards.map((card, idx) => {
            const meta = KIND_META[card.kind];
            const Icon = meta.icon;
            const summary = formatCardSummary(card, session);
            return (
              <article
                key={card.id}
                className={`mf-card ${card.kind === 'observation' ? 'is-kaizen' : ''}`}
              >
                <div className="mf-card-row">
                  <span className={`mf-node-badge ${meta.badgeCls}`}>
                    <Icon size={16} />
                  </span>
                  <button
                    type="button"
                    className="mf-card-main-btn"
                    onClick={() => onOpenCard(card.id)}
                  >
                    <div className="mf-card-title-line">
                      <span className="mf-card-title">{card.name || '未命名卡片'}</span>
                      <span className="mf-card-kind">{meta.label}</span>
                    </div>
                    <div className="mf-card-sub tabular-nums">{summary}</div>
                  </button>
                  <button
                    type="button"
                    className="mf-icon-btn"
                    disabled={idx === 0}
                    aria-label="上移"
                    onClick={() => onMoveCard(card.id, -1)}
                  >
                    <ArrowUp size={14} />
                  </button>
                  <button
                    type="button"
                    className="mf-icon-btn"
                    disabled={idx === branchCards.length - 1}
                    aria-label="下移"
                    onClick={() => onMoveCard(card.id, 1)}
                  >
                    <ArrowDown size={14} />
                  </button>
                </div>
              </article>
            );
          })
        )}
      </div>

      <nav className="mf-bottom-dock" aria-label="快捷新建现场卡片">
        {DOCK_ITEMS.map((item) => {
          const Icon = KIND_META[item.kind].icon;
          return (
            <button
              key={item.kind}
              type="button"
              className={`mf-dock-btn ${item.primary ? 'is-primary' : ''}`}
              onClick={() => onAddCard(item.kind)}
            >
              <Icon size={15} />
              <span>{item.label}</span>
            </button>
          );
        })}
      </nav>
    </>
  );
}
