import type { FieldAttachmentMeta, FieldCard, FieldSession } from '../types';
import { getBlob } from './fieldDb';
import { extensionFromMime } from './mediaUtils';
import { buildZipBlob, type ZipEntryInput } from './zipWriter';

export interface PreExportNotice {
  severity: 'high' | 'medium' | 'low';
  text: string;
}

export interface PreExportSummary {
  cardCount: number;
  attachmentCount: number;
  stopwatchCount: number;
  mergeCount: number;
  notices: PreExportNotice[];
}

export function computePreExportCheck(session: FieldSession): PreExportSummary {
  const mergeTargets = new Set(
    session.cards
      .filter((c) => c.branch !== '主线' && Boolean(c.mergeIntoCardId))
      .map((c) => c.mergeIntoCardId as string),
  );

  const notices: PreExportNotice[] = [
    { severity: 'high', text: '客户日需求量与班次工时（导入桌面端后需向计划部核对）' },
  ];

  let stopwatchCount = 0;
  for (const c of session.cards) {
    const label = c.name.trim() || '未命名卡片';
    if (c.kind === 'process') {
      if (c.ctSamplesSec.length === 0) {
        notices.push({ severity: 'high', text: `「${label}」尚未测周期 CT，导入后将列为高优缺失` });
      } else {
        stopwatchCount += 1;
      }
      notices.push({ severity: 'medium', text: `「${label}」换型/批量/可用率/良率待工厂系统导数对账` });
      if (mergeTargets.has(c.id)) {
        notices.push({ severity: 'medium', text: `「${label}」含支线汇入，将升级为组装工序待核 BOM 倍率` });
      }
    } else if (c.kind === 'inventory' || c.kind === 'supermarket') {
      if (c.wipQuantity === undefined || c.wipQuantity <= 0) {
        notices.push({ severity: 'high', text: `「${label}」未清点当前数量，建议现场目视清点后再导` });
      }
      if (c.kind === 'supermarket') {
        notices.push({ severity: 'medium', text: `「${label}」安全库存与看板张数待计划/物料补录` });
      }
    }
    if (c.kind !== 'observation' && c.flowToNext === 'unknown') {
      notices.push({ severity: 'low', text: `「${label}」流向待定，桌面端暂按推式占位并标「待核实流向」` });
    }
  }

  const attachmentCount = session.confidentialMode
    ? 0
    : session.cards.reduce((acc, c) => acc + c.attachments.length, 0);

  return {
    cardCount: session.cards.length,
    attachmentCount,
    stopwatchCount,
    mergeCount: mergeTargets.size,
    notices,
  };
}

export async function buildSessionZip(session: FieldSession): Promise<{
  blob: Blob;
  file: File;
  filename: string;
  attachmentCount: number;
}> {
  const encoder = new TextEncoder();
  const entries: ZipEntryInput[] = [];
  const normalizedCards: FieldCard[] = [];
  let attachmentCount = 0;

  for (const card of session.cards) {
    const normalizedAtts: FieldAttachmentMeta[] = [];
    if (!session.confidentialMode) {
      for (const att of card.attachments) {
        const blob = await getBlob(att.id);
        if (!blob) continue;
        const ext = extensionFromMime(att.mimeType, att.kind);
        const zipPath = att.zipPath || `media/${att.id}.${ext}`;
        const data = new Uint8Array(await blob.arrayBuffer());
        entries.push({ name: zipPath, data });
        normalizedAtts.push({ ...att, zipPath, sizeBytes: data.length });
        attachmentCount += 1;
      }
    }
    normalizedCards.push({ ...card, attachments: normalizedAtts });
  }

  const exportPayload: FieldSession = {
    ...session,
    cards: normalizedCards,
  };
  entries.unshift({
    name: 'capture.json',
    data: encoder.encode(JSON.stringify(exportPayload, null, 2)),
  });

  const safeTitle = (session.title || 'vsm-field').replace(/[\\/:*?"<>|]/g, '_');
  const filename = `${safeTitle}.vsmfield.zip`;
  const blob = buildZipBlob(entries);
  const file = new File([blob], filename, { type: 'application/zip' });
  return { blob, file, filename, attachmentCount };
}

export function downloadZipBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export async function shareOrDownloadZip(
  file: File,
  blob: Blob,
  filename: string,
  title: string,
): Promise<'shared' | 'downloaded' | 'cancelled'> {
  const nav = navigator as Navigator & {
    canShare?: (data: ShareData) => boolean;
  };
  if (typeof nav.share === 'function' && (!nav.canShare || nav.canShare({ files: [file] }))) {
    try {
      await nav.share({
        files: [file],
        title: `VSM 现场采集包：${title}`,
        text: '请导入 CHAGE and ASKA 桌面端生成现状草图骨架与待核实清单',
      });
      return 'shared';
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return 'cancelled';
      }
    }
  }
  downloadZipBlob(blob, filename);
  return 'downloaded';
}
