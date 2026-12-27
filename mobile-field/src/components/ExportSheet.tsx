import { Download, Share2 } from 'lucide-react';
import { computePreExportCheck } from '../lib/exportPackage';
import type { FieldSession } from '../types';

interface ExportSheetProps {
  session: FieldSession;
  busy: boolean;
  onClose: () => void;
  onShareZip: () => void;
  onDownloadZip: () => void;
}

export function ExportSheet({
  session,
  busy,
  onClose,
  onShareZip,
  onDownloadZip,
}: ExportSheetProps) {
  const summary = computePreExportCheck(session);

  return (
    <div className="mf-sheet-backdrop" onClick={onClose}>
      <div
        className="mf-sheet-panel"
        role="dialog"
        aria-label="导出交接至桌面端"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mf-sheet-head">
          <strong style={{ fontSize: 15 }}>导出交接至 CHAGE and ASKA 桌面端</strong>
          <button type="button" className="mf-btn" onClick={onClose}>
            关闭
          </button>
        </div>

        <div className="mf-sheet-body">
          <div
            style={{
              background: 'var(--color-surface-subtle)',
              border: '1px solid var(--color-border)',
              borderRadius: 10,
              padding: 12,
              display: 'flex',
              flexDirection: 'column',
              gap: 4,
              fontSize: 12,
              color: 'var(--color-text-secondary)',
            }}
          >
            <div style={{ fontWeight: 700, color: 'var(--color-text)', marginBottom: 2 }}>
              打包摘要
            </div>
            <div>• 调研名称：{session.title || '未命名调研'}</div>
            <div className="tabular-nums">
              • 卡片：{summary.cardCount} 张（秒表实测工序 {summary.stopwatchCount} 道 · 支线合流{' '}
              {summary.mergeCount} 处）
            </div>
            <div className="tabular-nums">
              • 附件：{summary.attachmentCount} 个
              {session.confidentialMode ? '（已启用保密模式，将自动剥离历史附件）' : ''}
            </div>
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--color-text-muted)' }}>
              导入桌面端后预计生成「待核实清单」（{summary.notices.length} 项）
            </div>
            {summary.notices.slice(0, 6).map((notice, idx) => (
              <div
                key={`${idx}-${notice.text}`}
                className={`mf-notice-item is-${notice.severity}`}
              >
                {notice.text}
              </div>
            ))}
            {summary.notices.length > 6 && (
              <div style={{ fontSize: 12, color: 'var(--color-text-subtle)' }}>
                其余 {summary.notices.length - 6} 项将在导入桌面端后自动汇总至补录表。
              </div>
            )}
          </div>

          <button
            type="button"
            className="mf-btn is-primary"
            style={{ height: 40, fontSize: 13 }}
            disabled={busy || session.cards.length === 0}
            onClick={onShareZip}
          >
            <Share2 size={15} />
            <span>系统分享发送至电脑 (AirDrop / 微信 / 附近分享)</span>
          </button>

          <button
            type="button"
            className="mf-btn"
            style={{ height: 40, fontSize: 13 }}
            disabled={busy || session.cards.length === 0}
            onClick={onDownloadZip}
          >
            <Download size={15} />
            <span>保存离线数据包 (.vsmfield.zip)</span>
          </button>
        </div>
      </div>
    </div>
  );
}
