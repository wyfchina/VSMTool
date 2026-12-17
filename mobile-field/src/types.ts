export type FieldCardKind = 'process' | 'inventory' | 'supermarket' | 'transport' | 'observation';
export type FieldFlowKind = 'push' | 'pull' | 'fifo' | 'unknown';
export type FieldSeverity = '高' | '中' | '低';

export interface FieldAttachmentMeta {
  id: string;
  kind: 'photo' | 'audio';
  name: string;
  mimeType: string;
  sizeBytes: number;
  durationSec?: number;
  createdAt: string;
  zipPath?: string;
}

export interface FieldCard {
  id: string;
  kind: FieldCardKind;
  name: string;
  branch: string;
  mergeIntoCardId?: string;
  flowToNext: FieldFlowKind;
  ctSamplesSec: number[];
  operators?: number;
  machines?: number;
  wipQuantity?: number;
  wipFormulaNote: string;
  transportNote: string;
  severity: FieldSeverity;
  notes: string;
  attachments: FieldAttachmentMeta[];
}

export interface FieldSession {
  version: '1.0';
  id: string;
  title: string;
  factoryName: string;
  productFamily: string;
  confidentialMode: boolean;
  branches: string[];
  globalNotes: string;
  cards: FieldCard[];
  createdAt: string;
  updatedAt: string;
}
