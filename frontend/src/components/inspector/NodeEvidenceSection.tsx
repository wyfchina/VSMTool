import { useState } from 'react';
import type { Node } from '@xyflow/react';
import { Camera, Mic, Timer, Trash2, X } from 'lucide-react';
import { useVsmStore } from '../../store/useVsmStore';
import type { FieldEvidenceDTO, VsmNodeData } from '../../types/vsm';

export function NodeEvidenceSection({ node }: { node: Node<VsmNodeData> }) {
  const [previewPhoto, setPreviewPhoto] = useState<FieldEvidenceDTO | null>(null);
  const fieldEvidences = useVsmStore((s) => s.fieldEvidences);
  const deleteFieldEvidence = useVsmStore((s) => s.deleteFieldEvidence);

  const nodeEvidences = fieldEvidences.filter((ev) => ev.node_id === node.id);
  const photos = nodeEvidences.filter((ev) => ev.kind === 'photo');
  const audios = nodeEvidences.filter((ev) => ev.kind === 'audio');
  const samples = Array.isArray(node.data.fieldCtSamplesSec)
    ? (node.data.fieldCtSamplesSec as number[])
    : [];
  const fieldNotes = typeof node.data.fieldNotes === 'string' ? node.data.fieldNotes.trim() : '';

  if (nodeEvidences.length === 0 && samples.length === 0 && !fieldNotes) {
    return null;
  }

  const avgSample =
    samples.length > 0 ? samples.reduce((acc, v) => acc + Number(v || 0), 0) / samples.length : 0;

  return (
    <div className="insp-evidence-box">
      <div className="insp-evidence-title">现场采证原件</div>

      {samples.length > 0 && (
        <div className="insp-evidence-block">
          <div className="insp-evidence-sub">
            <Timer size={12} /> 秒表实测 {samples.length} 次 · 均值 {avgSample.toFixed(2)} s
          </div>
          <div className="insp-sample-list">
            {samples.map((s, idx) => (
              <span key={`${idx}-${s}`} className="insp-sample-tag">
                {s}s
              </span>
            ))}
          </div>
        </div>
      )}

      {fieldNotes && (
        <div className="insp-evidence-note">
          <strong>现场备注：</strong>
          {fieldNotes}
        </div>
      )}

      {photos.length > 0 && (
        <div className="insp-evidence-block">
          <div className="insp-evidence-sub">
            <Camera size={12} /> 现场照片（{photos.length}）
          </div>
          <div className="insp-photo-grid">
            {photos.map((ev) => (
              <div key={ev.id} className="insp-photo-thumb">
                <button
                  type="button"
                  className="insp-photo-open"
                  onClick={() => setPreviewPhoto(ev)}
                  title={`放大查看 ${ev.filename}`}
                >
                  <img src={ev.url} alt={ev.filename} />
                </button>
                <button
                  type="button"
                  className="insp-photo-del"
                  aria-label={`删除照片 ${ev.filename}`}
                  onClick={() => void deleteFieldEvidence(ev.id)}
                >
                  <Trash2 size={11} />
                </button>
              </div>
            ))}
          </div>
        </div>
      )}

      {audios.length > 0 && (
        <div className="insp-evidence-block">
          <div className="insp-evidence-sub">
            <Mic size={12} /> 短语音备忘（{audios.length}）
          </div>
          <div className="insp-audio-list">
            {audios.map((ev) => (
              <div key={ev.id} className="insp-audio-item">
                <div className="insp-audio-meta">
                  <span>{ev.filename}</span>
                  {ev.duration_sec ? <span>{ev.duration_sec.toFixed(1)}s</span> : null}
                  <button
                    type="button"
                    className="ft-btn is-danger"
                    aria-label={`删除语音 ${ev.filename}`}
                    onClick={() => void deleteFieldEvidence(ev.id)}
                  >
                    <Trash2 size={12} />
                  </button>
                </div>
                <audio controls preload="none" src={ev.url} />
              </div>
            ))}
          </div>
        </div>
      )}

      {previewPhoto && (
        <div className="insp-lightbox" onClick={() => setPreviewPhoto(null)}>
          <div className="insp-lightbox-inner" onClick={(e) => e.stopPropagation()}>
            <div className="insp-lightbox-head">
              <span>{previewPhoto.filename}</span>
              <button
                type="button"
                className="hdr-icon-btn"
                onClick={() => setPreviewPhoto(null)}
                aria-label="关闭大图"
              >
                <X size={16} />
              </button>
            </div>
            <img src={previewPhoto.url} alt={previewPhoto.filename} />
          </div>
        </div>
      )}
    </div>
  );
}
