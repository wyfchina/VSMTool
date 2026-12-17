import { useEffect, useRef, useState } from 'react';
import { Camera, Mic, Play, Square, Timer, Trash2 } from 'lucide-react';
import { FLOW_OPTIONS, KIND_META } from '../lib/cardMeta';
import type { FieldCard, FieldSeverity } from '../types';

interface CardSheetProps {
  card: FieldCard;
  confidentialMode: boolean;
  blobUrls: Record<string, string>;
  recordingCardId: string | null;
  recordingSec: number;
  onClose: () => void;
  onDeleteCard: (cardId: string) => void;
  onUpdateCard: (cardId: string, patch: Partial<FieldCard>) => void;
  onPhotoSelected: (cardId: string, file: File) => void;
  onStartRecording: (cardId: string) => void;
  onStopRecording: () => void;
  onRemoveAttachment: (cardId: string, attId: string) => void;
}

export function CardSheet({
  card,
  confidentialMode,
  blobUrls,
  recordingCardId,
  recordingSec,
  onClose,
  onDeleteCard,
  onUpdateCard,
  onPhotoSelected,
  onStartRecording,
  onStopRecording,
  onRemoveAttachment,
}: CardSheetProps) {
  const [swRunning, setSwRunning] = useState(false);
  const [swElapsedMs, setSwElapsedMs] = useState(0);
  const swStartRef = useRef(0);
  const [boxes, setBoxes] = useState('');
  const [perBox, setPerBox] = useState('');
  const [previewPhotoUrl, setPreviewPhotoUrl] = useState<string | null>(null);
  const photoInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setSwRunning(false);
    setSwElapsedMs(0);
  }, [card.id]);

  useEffect(() => {
    if (!swRunning) return;
    const timer = window.setInterval(() => {
      setSwElapsedMs(performance.now() - swStartRef.current);
    }, 80);
    return () => window.clearInterval(timer);
  }, [swRunning]);

  const meta = KIND_META[card.kind];
  const Icon = meta.icon;
  const avgCt =
    card.ctSamplesSec.length > 0
      ? (
          card.ctSamplesSec.reduce((acc, v) => acc + v, 0) / card.ctSamplesSec.length
        ).toFixed(2)
      : null;

  const startStopwatch = () => {
    swStartRef.current = performance.now();
    setSwElapsedMs(0);
    setSwRunning(true);
  };

  const lapStopwatch = () => {
    const now = performance.now();
    const sec = Math.max(0.2, Number(((now - swStartRef.current) / 1000).toFixed(2)));
    swStartRef.current = now;
    setSwElapsedMs(0);
    onUpdateCard(card.id, { ctSamplesSec: [...card.ctSamplesSec, sec] });
  };

  const stopStopwatch = () => {
    setSwRunning(false);
    setSwElapsedMs(0);
  };

  const isRecThisCard = recordingCardId === card.id;
  const photos = card.attachments.filter((a) => a.kind === 'photo');
  const audios = card.attachments.filter((a) => a.kind === 'audio');

  return (
    <div className="mf-sheet-backdrop" onClick={onClose}>
      <div
        className="mf-sheet-panel"
        role="dialog"
        aria-label={`编辑${meta.label}卡片`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mf-sheet-head">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <span className={`mf-node-badge ${meta.badgeCls}`}>
              <Icon size={15} />
            </span>
            <strong style={{ fontSize: 15 }}>编辑{meta.label}卡片</strong>
          </div>
          <div style={{ display: 'flex', gap: 6 }}>
            <button
              type="button"
              className="mf-btn is-danger-soft"
              onClick={() => onDeleteCard(card.id)}
            >
              删除
            </button>
            <button type="button" className="mf-btn is-primary" onClick={onClose}>
              完成
            </button>
          </div>
        </div>

        <div className="mf-sheet-body">
          <label className="mf-field">
            <span className="mf-field-label">名称</span>
            <input
              type="text"
              className="mf-input"
              value={card.name}
              onChange={(e) => onUpdateCard(card.id, { name: e.target.value })}
            />
          </label>

          {card.kind !== 'observation' && (
            <div className="mf-field">
              <span className="mf-field-label">去向下游流向</span>
              <div className="mf-pill-group">
                {FLOW_OPTIONS.map((opt) => (
                  <button
                    key={opt.value}
                    type="button"
                    className={`mf-choice-pill ${card.flowToNext === opt.value ? 'is-active' : ''}`}
                    onClick={() => onUpdateCard(card.id, { flowToNext: opt.value })}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
            </div>
          )}

          {card.kind === 'process' && (
            <>
              <div className="mf-stopwatch-box">
                <div className="mf-stopwatch-top">
                  <div>
                    <div style={{ fontSize: 12, color: 'var(--color-text-muted)' }}>
                      现场秒表测时（点记件入样）
                    </div>
                    <div className="mf-stopwatch-val tabular-nums">
                      {swRunning
                        ? `${(swElapsedMs / 1000).toFixed(1)} s`
                        : avgCt
                          ? `均值 ${avgCt} s`
                          : '0.0 s'}
                    </div>
                  </div>
                  <div style={{ display: 'flex', gap: 6 }}>
                    {!swRunning ? (
                      <button type="button" className="mf-btn is-primary" onClick={startStopwatch}>
                        <Play size={13} /> 开始测时
                      </button>
                    ) : (
                      <>
                        <button
                          type="button"
                          className="mf-btn"
                          style={{
                            background: '#059669',
                            borderColor: '#059669',
                            color: '#ffffff',
                          }}
                          onClick={lapStopwatch}
                        >
                          <Timer size={13} /> 记 1 件
                        </button>
                        <button
                          type="button"
                          className="mf-btn"
                          style={{
                            background: '#dc2626',
                            borderColor: '#dc2626',
                            color: '#ffffff',
                          }}
                          onClick={stopStopwatch}
                        >
                          <Square size={13} /> 停止
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {card.ctSamplesSec.length > 0 ? (
                  <div className="mf-sample-row">
                    {card.ctSamplesSec.map((sec, idx) => (
                      <span key={`${idx}-${sec}`} className="mf-sample-chip tabular-nums">
                        {sec}s
                        <button
                          type="button"
                          aria-label="删除样本"
                          onClick={() =>
                            onUpdateCard(card.id, {
                              ctSamplesSec: card.ctSamplesSec.filter((_, i) => i !== idx),
                            })
                          }
                        >
                          ×
                        </button>
                      </span>
                    ))}
                  </div>
                ) : (
                  <div style={{ fontSize: 12, color: 'var(--color-text-subtle)' }}>
                    暂无测时样本；也可留空，导入桌面端后再由 IE 补测。
                  </div>
                )}
              </div>

              <div className="mf-stepper-grid">
                <div className="mf-stepper-card">
                  <span>并行机台</span>
                  <div className="mf-stepper-ctrl tabular-nums">
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateCard(card.id, { machines: Math.max(1, (card.machines ?? 1) - 1) })
                      }
                    >
                      -
                    </button>
                    <span>{card.machines ?? 1}</span>
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateCard(card.id, { machines: (card.machines ?? 1) + 1 })
                      }
                    >
                      +
                    </button>
                  </div>
                </div>
                <div className="mf-stepper-card">
                  <span>操作人数</span>
                  <div className="mf-stepper-ctrl tabular-nums">
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateCard(card.id, { operators: Math.max(0, (card.operators ?? 1) - 1) })
                      }
                    >
                      -
                    </button>
                    <span>{card.operators ?? 1}</span>
                    <button
                      type="button"
                      onClick={() =>
                        onUpdateCard(card.id, { operators: (card.operators ?? 1) + 1 })
                      }
                    >
                      +
                    </button>
                  </div>
                </div>
              </div>
            </>
          )}

          {(card.kind === 'inventory' || card.kind === 'supermarket') && (
            <>
              <label className="mf-field">
                <span className="mf-field-label">当前在制品数量（件）</span>
                <input
                  type="number"
                  min={0}
                  inputMode="decimal"
                  className="mf-input tabular-nums"
                  placeholder="直接输入或用下方快算填入"
                  value={card.wipQuantity ?? ''}
                  onChange={(e) =>
                    onUpdateCard(card.id, {
                      wipQuantity:
                        e.target.value === '' ? undefined : Math.max(0, Number(e.target.value)),
                    })
                  }
                />
              </label>
              <div className="mf-calc-row">
                <input
                  type="number"
                  min={1}
                  inputMode="numeric"
                  className="mf-input tabular-nums"
                  placeholder="托/箱数"
                  value={boxes}
                  onChange={(e) => setBoxes(e.target.value)}
                />
                <span>×</span>
                <input
                  type="number"
                  min={1}
                  inputMode="numeric"
                  className="mf-input tabular-nums"
                  placeholder="每托件"
                  value={perBox}
                  onChange={(e) => setPerBox(e.target.value)}
                />
                <button
                  type="button"
                  className="mf-btn is-primary"
                  onClick={() => {
                    const b = Number(boxes);
                    const p = Number(perBox);
                    if (b > 0 && p > 0) {
                      onUpdateCard(card.id, {
                        wipQuantity: Math.round(b * p),
                        wipFormulaNote: `${b} 托/箱 × ${p} 件`,
                      });
                    }
                  }}
                >
                  快算填入
                </button>
              </div>
            </>
          )}

          {card.kind === 'transport' && (
            <label className="mf-field">
              <span className="mf-field-label">搬运方式与距离简注</span>
              <input
                type="text"
                className="mf-input"
                placeholder="如：叉车周转，约 80 米，每小时 2 趟"
                value={card.transportNote}
                onChange={(e) => onUpdateCard(card.id, { transportNote: e.target.value })}
              />
            </label>
          )}

          {card.kind === 'observation' && (
            <div className="mf-field">
              <span className="mf-field-label">严重优先级</span>
              <div className="mf-pill-group">
                {(['高', '中', '低'] as FieldSeverity[]).map((sev) => (
                  <button
                    key={sev}
                    type="button"
                    className={`mf-choice-pill ${card.severity === sev ? 'is-warn-active' : ''}`}
                    onClick={() => onUpdateCard(card.id, { severity: sev })}
                  >
                    {sev}
                  </button>
                ))}
              </div>
            </div>
          )}

          <label className="mf-field">
            <span className="mf-field-label">现场文字备注</span>
            <textarea
              className="mf-textarea"
              placeholder="记录异常现象、换型痛点、待向工厂核实的问题…"
              value={card.notes}
              onChange={(e) => onUpdateCard(card.id, { notes: e.target.value })}
            />
          </label>

          {!confidentialMode && (
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
                paddingTop: 10,
                borderTop: '1px solid var(--color-border)',
              }}
            >
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  ref={photoInputRef}
                  type="file"
                  accept="image/*"
                  capture="environment"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) onPhotoSelected(card.id, file);
                    e.target.value = '';
                  }}
                />
                <button
                  type="button"
                  className="mf-btn"
                  style={{ flex: 1 }}
                  onClick={() => photoInputRef.current?.click()}
                >
                  <Camera size={14} /> 拍照 / 选图
                </button>

                {!isRecThisCard ? (
                  <button
                    type="button"
                    className="mf-btn"
                    style={{ flex: 1 }}
                    disabled={Boolean(recordingCardId)}
                    onClick={() => onStartRecording(card.id)}
                  >
                    <Mic size={14} /> 录短语音
                  </button>
                ) : (
                  <button
                    type="button"
                    className="mf-btn"
                    style={{
                      flex: 1,
                      background: '#dc2626',
                      borderColor: '#dc2626',
                      color: '#ffffff',
                    }}
                    onClick={onStopRecording}
                  >
                    <Square size={13} /> 停止 ({recordingSec}s)
                  </button>
                )}
              </div>

              {isRecThisCard && recordingSec > 90 && (
                <div style={{ fontSize: 12, color: '#b45309' }}>
                  已录超过 90 秒，建议停止并按工位分段留存短备忘，方便桌面端听写核对。
                </div>
              )}

              {photos.length > 0 && (
                <div className="mf-photo-grid">
                  {photos.map((att) => (
                    <div key={att.id} className="mf-photo-card">
                      {blobUrls[att.id] && (
                        <img
                          src={blobUrls[att.id]}
                          alt={att.name}
                          onClick={() => setPreviewPhotoUrl(blobUrls[att.id])}
                        />
                      )}
                      <button
                        type="button"
                        className="mf-photo-del"
                        aria-label={`删除照片 ${att.name}`}
                        onClick={() => onRemoveAttachment(card.id, att.id)}
                      >
                        ×
                      </button>
                    </div>
                  ))}
                </div>
              )}

              {audios.length > 0 && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {audios.map((att) => (
                    <div key={att.id} className="mf-audio-row">
                      {blobUrls[att.id] ? (
                        <audio controls src={blobUrls[att.id]} />
                      ) : (
                        <span style={{ flex: 1, fontSize: 12 }}>{att.name}</span>
                      )}
                      <button
                        type="button"
                        className="mf-icon-btn"
                        aria-label={`删除语音 ${att.name}`}
                        onClick={() => onRemoveAttachment(card.id, att.id)}
                      >
                        <Trash2 size={13} />
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>

      {previewPhotoUrl && (
        <div
          className="mf-lightbox"
          onClick={(e) => {
            e.stopPropagation();
            setPreviewPhotoUrl(null);
          }}
        >
          <img src={previewPhotoUrl} alt="现场照片大图" />
        </div>
      )}
    </div>
  );
}
