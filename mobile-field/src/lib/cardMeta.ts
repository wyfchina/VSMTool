import { AlertTriangle, Factory, Layers, Sparkles, Truck, type LucideIcon } from 'lucide-react';
import type { FieldCard, FieldCardKind, FieldFlowKind, FieldSession } from '../types';

export const KIND_META: Record<
  FieldCardKind,
  { label: string; badgeCls: string; icon: LucideIcon }
> = {
  process: { label: '工序', badgeCls: 'is-process', icon: Factory },
  inventory: { label: '库存', badgeCls: 'is-inventory', icon: AlertTriangle },
  supermarket: { label: '超市', badgeCls: 'is-supermarket', icon: Layers },
  transport: { label: '搬运', badgeCls: 'is-transport', icon: Truck },
  observation: { label: '异常', badgeCls: 'is-observation', icon: Sparkles },
};

export const FLOW_OPTIONS: Array<{ value: FieldFlowKind; label: string }> = [
  { value: 'push', label: '推式' },
  { value: 'pull', label: '拉动' },
  { value: 'fifo', label: 'FIFO' },
  { value: 'unknown', label: '流向待定' },
];

export const FLOW_LABEL: Record<FieldFlowKind, string> = {
  push: '推式',
  pull: '拉动',
  fifo: 'FIFO',
  unknown: '流向待定',
};

export function formatCardSummary(card: FieldCard, session: FieldSession): string {
  const parts: string[] = [];
  if (card.kind === 'process') {
    if (card.ctSamplesSec.length > 0) {
      const avg = (
        card.ctSamplesSec.reduce((acc, v) => acc + v, 0) / card.ctSamplesSec.length
      ).toFixed(1);
      parts.push(`CT均值 ${avg}s (${card.ctSamplesSec.length}次)`);
    } else {
      parts.push('未测CT');
    }
    parts.push(`${card.machines ?? 1}机/${card.operators ?? 1}人`);
  } else if (card.kind === 'inventory' || card.kind === 'supermarket') {
    parts.push(card.wipQuantity !== undefined ? `${card.wipQuantity} 件` : '未清点');
    if (card.wipFormulaNote) {
      parts.push(card.wipFormulaNote);
    }
  } else if (card.kind === 'transport') {
    parts.push(card.transportNote.trim() || '搬运方式待填');
  } else {
    parts.push(`优先级: ${card.severity}`);
  }

  if (card.kind !== 'observation') {
    parts.push(FLOW_LABEL[card.flowToNext]);
  }
  if (!session.confidentialMode && card.attachments.length > 0) {
    parts.push(`${card.attachments.length}附件`);
  }
  return parts.join(' · ');
}
