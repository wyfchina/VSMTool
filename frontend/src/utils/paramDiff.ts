import type { VsmNodeData } from '../types/vsm';

export interface ParamChangeItem {
  key: string;
  label: string;
  before: string;
  after: string;
}

export interface NodeParamDiff {
  status: 'added' | 'modified' | 'same';
  changes: ParamChangeItem[];
}

const TRACKED_FIELDS: { key: keyof VsmNodeData; label: string; unit?: string }[] = [
  { key: 'label', label: '名称' },
  { key: 'cycleTimeSec', label: '周期CT', unit: 's' },
  { key: 'changeoverTimeSec', label: '换型CO', unit: 's' },
  { key: 'setupMode', label: '换型模式' },
  { key: 'batchSize', label: '批量' },
  { key: 'machines', label: '机台数' },
  { key: 'operators', label: '人数' },
  { key: 'uptimePct', label: '可用率', unit: '%' },
  { key: 'yieldPct', label: '良率', unit: '%' },
  { key: 'isValueAdding', label: '增值否' },
  { key: 'bomMultiplier', label: 'BOM倍率' },
  { key: 'shiftCalendarId', label: '班次日历' },
  { key: 'quantity', label: '库存量' },
  { key: 'safetyStock', label: '安全库存' },
  { key: 'reorderPoint', label: '再订购点' },
  { key: 'delayTimeSec', label: '入库延期', unit: 's' },
  { key: 'maxCapacity', label: '容量上限' },
  { key: 'transportationTimeMin', label: '运输耗时', unit: '分' },
  { key: 'leadTimeMin', label: '通过时间', unit: '分' },
  { key: 'dispositionIntervalHours', label: '排程间隔', unit: 'h' },
  { key: 'leadTimeThresholdHours', label: '交付阈值', unit: 'h' },
];

function fmtVal(
  key: string,
  val: unknown,
  unit: string | undefined,
  shiftCalNames: Record<string, string>,
): string {
  if (val === undefined || val === null || val === '') return '-';
  if (key === 'shiftCalendarId') {
    return shiftCalNames[String(val)] ?? String(val);
  }
  if (typeof val === 'boolean') return val ? '是' : '否';
  return `${String(val)}${unit ?? ''}`;
}

export function computeNodeParamDiff(
  nodeId: string,
  nodeType: string | undefined,
  currentData: VsmNodeData,
  baselineNodesMap: Record<string, { type: string; data: VsmNodeData }>,
  shiftCalNames: Record<string, string>,
): NodeParamDiff {
  const base = baselineNodesMap[nodeId];
  if (!base) {
    return { status: 'added', changes: [] };
  }
  const changes: ParamChangeItem[] = [];
  if (base.type !== nodeType) {
    changes.push({
      key: 'type',
      label: '类型',
      before: base.type,
      after: nodeType ?? '-',
    });
  }
  for (const field of TRACKED_FIELDS) {
    const a = currentData[field.key];
    const b = base.data[field.key];
    const normA = a === undefined || a === null || a === '' ? undefined : a;
    const normB = b === undefined || b === null || b === '' ? undefined : b;
    if (field.key === 'isValueAdding') {
      const ba = normA === undefined ? true : Boolean(normA);
      const bb = normB === undefined ? true : Boolean(normB);
      if (ba === bb) continue;
    } else if (field.key === 'bomMultiplier') {
      const na = normA === undefined ? 1 : Number(normA);
      const nb = normB === undefined ? 1 : Number(normB);
      if (na === nb) continue;
    } else if (JSON.stringify(normA) === JSON.stringify(normB)) {
      continue;
    }
    changes.push({
      key: String(field.key),
      label: field.label,
      before: fmtVal(String(field.key), normB, field.unit, shiftCalNames),
      after: fmtVal(String(field.key), normA, field.unit, shiftCalNames),
    });
  }
  if (
    JSON.stringify(currentData.setupMatrix ?? null) !==
    JSON.stringify(base.data.setupMatrix ?? null)
  ) {
    changes.push({
      key: 'setupMatrix',
      label: '换型矩阵',
      before: '原配置',
      after: '已调整',
    });
  }
  if (
    JSON.stringify(currentData.productEntries ?? []) !==
    JSON.stringify(base.data.productEntries ?? [])
  ) {
    changes.push({
      key: 'productEntries',
      label: '产品明细',
      before: `${(base.data.productEntries ?? []).length}项`,
      after: `${(currentData.productEntries ?? []).length}项`,
    });
  }

  return {
    status: changes.length > 0 ? 'modified' : 'same',
    changes,
  };
}
