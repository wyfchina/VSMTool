import { Plus, Trash2 } from 'lucide-react';
import type { FieldSession } from '../types';

interface HomeViewProps {
  sessions: FieldSession[];
  online: boolean;
  onCreateSession: () => void;
  onOpenSession: (sessionId: string) => void;
  onDeleteSession: (sessionId: string) => void;
}

function formatShortTime(iso: string): string {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso;
    const mm = String(d.getMonth() + 1).padStart(2, '0');
    const dd = String(d.getDate()).padStart(2, '0');
    const hh = String(d.getHours()).padStart(2, '0');
    const mi = String(d.getMinutes()).padStart(2, '0');
    return `${mm}-${dd} ${hh}:${mi}`;
  } catch {
    return iso;
  }
}

export function HomeView({
  sessions,
  online,
  onCreateSession,
  onOpenSession,
  onDeleteSession,
}: HomeViewProps) {
  return (
    <>
      <header className="mf-topbar">
        <span className="mf-brand-mark">V</span>
        <div className="mf-topbar-title-wrap" style={{ cursor: 'default' }}>
          <span className="mf-topbar-title">VSM 现场采集</span>
          <span className="mf-topbar-sub">离线草图采集 · 第二主线</span>
        </div>
        <button type="button" className="mf-btn is-primary" onClick={onCreateSession}>
          <Plus size={14} />
          <span>新建调研</span>
        </button>
      </header>

      <div className="mf-scroll-body">
        <div className="mf-banner is-ok">
          <span>
            {online
              ? '离线存储已就绪（断网也可在车间继续采集）'
              : '当前处于离线状态 · 数据将安全保存于本机'}
          </span>
          <span className={`mf-net-dot ${online ? '' : 'is-offline'}`} />
        </div>

        {sessions.length === 0 ? (
          <div className="mf-empty-box">
            还没有现场调研记录。
            <br />
            点击右上角「+ 新建调研」即可开始单手走线记录。
          </div>
        ) : (
          sessions.map((s) => {
            const attCount = s.confidentialMode
              ? 0
              : s.cards.reduce((acc, c) => acc + c.attachments.length, 0);
            return (
              <article key={s.id} className="mf-card">
                <div className="mf-card-row">
                  <button
                    type="button"
                    className="mf-card-main-btn"
                    onClick={() => onOpenSession(s.id)}
                  >
                    <div className="mf-card-title">{s.title || '未命名调研'}</div>
                    <div className="mf-card-sub">
                      {s.factoryName || '未填厂区'} · {s.productFamily || '未填产品族'}
                    </div>
                  </button>
                  <span
                    className={`mf-pill-tag ${s.confidentialMode ? 'is-amber' : 'is-blue'}`}
                  >
                    {s.confidentialMode ? '保密禁拍' : '标准采集'}
                  </span>
                </div>

                <div className="mf-card-footer">
                  <span className="tabular-nums">
                    {s.cards.length} 张卡片 · {attCount} 个附件 · {formatShortTime(s.updatedAt)}
                  </span>
                  <button
                    type="button"
                    className="mf-icon-btn"
                    aria-label={`删除调研 ${s.title}`}
                    onClick={() => onDeleteSession(s.id)}
                  >
                    <Trash2 size={14} />
                  </button>
                </div>
              </article>
            );
          })
        )}
      </div>
    </>
  );
}
