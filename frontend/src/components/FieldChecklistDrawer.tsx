import { CheckCircle2, ClipboardCheck, Download, X } from 'lucide-react';
import { api } from '../api/client';
import { useUiStore } from '../store/useUiStore';
import { useVsmStore } from '../store/useVsmStore';

const SEV_LABEL: Record<'high' | 'medium' | 'low', string> = {
  high: '高优',
  medium: '中',
  low: '低',
};

const STATUS_LABEL: Record<'missing' | 'unverified', string> = {
  missing: '缺失',
  unverified: '待对账',
};

export function FieldChecklistDrawer() {
  const open = useUiStore((s) => s.fieldChecklistOpen);
  const setOpen = useUiStore((s) => s.setFieldChecklistOpen);
  const currentAlternative = useVsmStore((s) => s.currentAlternative);
  const checklist = useVsmStore((s) => s.verificationChecklist);
  const setSelectedNode = useVsmStore((s) => s.setSelectedNode);
  const setInspectorCollapsed = useVsmStore((s) => s.setInspectorCollapsed);

  if (!open || !currentAlternative || !checklist) return null;

  const handleSelectItem = (nodeId?: string | null) => {
    if (!nodeId) return;
    setSelectedNode(nodeId);
    setInspectorCollapsed(false);
  };

  return (
    <>
      <div className="diag-mask" onClick={() => setOpen(false)} aria-hidden="true" />
      <aside className="diag-drawer" aria-label="现场待核实清单抽屉">
        <div className="diag-header">
          <div className="diag-header-title">
            <ClipboardCheck size={16} color="#2563eb" />
            <span>待核实清单与现场采证</span>
          </div>
          <button
            type="button"
            className="hdr-icon-btn"
            onClick={() => setOpen(false)}
            aria-label="关闭待核实清单"
          >
            <X size={16} />
          </button>
        </div>

        <div className="diag-body">
          {checklist.is_field_draft && (
            <div className="diag-alert is-info">
              <div className="diag-alert-title">当前方案为现场草图骨架</div>
              <div className="diag-alert-meta">
                现场测时与目测数据已标明来源，建议导出补录表由工厂计划/设备/品质部门填回后再作为正式基线开展仿真。
              </div>
            </div>
          )}

          <section>
            <div className="diag-sec-title">核实进度与证据统计</div>
            <div className="diag-mini-grid">
              <div className="diag-mini-card">
                <div className="diag-mini-label">待核实总项</div>
                <div className="diag-mini-val">
                  {checklist.total_items} <span>项</span>
                </div>
              </div>
              <div className="diag-mini-card">
                <div className="diag-mini-label">高优 / 缺失</div>
                <div className="diag-mini-val">
                  {checklist.high_priority_count} / {checklist.missing_count}
                </div>
              </div>
              <div className="diag-mini-card">
                <div className="diag-mini-label">挂载现场照片</div>
                <div className="diag-mini-val">
                  {checklist.photo_count} <span>张</span>
                </div>
              </div>
              <div className="diag-mini-card">
                <div className="diag-mini-label">挂载语音备忘</div>
                <div className="diag-mini-val">
                  {checklist.audio_count} <span>段</span>
                </div>
              </div>
            </div>
          </section>

          <section>
            <a
              className="hdr-btn-primary"
              style={{
                width: '100%',
                justifyContent: 'center',
                textDecoration: 'none',
                boxSizing: 'border-box',
              }}
              href={api.exportVerificationXlsxUrl(currentAlternative.id)}
            >
              <Download size={14} />
              <span>导出《工厂待核实补录表.xlsx》</span>
            </a>
            <div style={{ fontSize: 12, color: '#64748b', marginTop: 8, lineHeight: 1.5 }}>
              客户填完后点击顶部「导入 / 导出 → 从 Excel 更新参数」即可自动回填消项。
            </div>
          </section>

          <section>
            <div className="diag-sec-title">待核实明细（{checklist.items.length}）</div>
            {checklist.items.length === 0 ? (
              <div className="diag-alert is-ok">
                <div className="diag-alert-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <CheckCircle2 size={14} /> 核心参数已核实齐备
                </div>
                <div className="diag-alert-meta">未发现缺失或待对账的草图字段。</div>
              </div>
            ) : (
              <div className="diag-alert-list">
                {checklist.items.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className={`diag-alert ${item.severity === 'high' ? 'is-high' : ''}`}
                    style={{
                      textAlign: 'left',
                      width: '100%',
                      borderTop: 'none',
                      borderRight: 'none',
                      borderBottom: 'none',
                      cursor: item.node_id ? 'pointer' : 'default',
                    }}
                    onClick={() => handleSelectItem(item.node_id)}
                  >
                    <div className="diag-alert-title">
                      [{SEV_LABEL[item.severity]} · {STATUS_LABEL[item.status]}] {item.node_label} —{' '}
                      {item.field_label}
                    </div>
                    <div className="diag-alert-meta">
                      当前值：{item.current_value} · 建议对接：{item.suggested_owner}
                    </div>
                    <div className="diag-alert-meta">{item.reason}</div>
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>
      </aside>
    </>
  );
}
