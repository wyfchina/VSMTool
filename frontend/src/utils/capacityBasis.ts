import type { CapacityBasis } from '../types/vsm';

/** 系统日产能口径的短标签，用于静态指标区与对比表标注 */
export const CAPACITY_BASIS_LABELS: Record<CapacityBasis, string> = {
  network_max_flow: '网络最大流',
  mix_constrained: '混线约束',
  min_fallback: '工序最小值',
  unavailable: '不可用',
  legacy: '旧口径结果',
};

/** 口径说明，鼠标悬停时展示 */
export const CAPACITY_BASIS_HINTS: Record<CapacityBasis, string> = {
  network_max_flow:
    '无品种路径约束：系统日产能取物料流网络最大流（工序产能按节点拆分计入）。',
  mix_constrained:
    '存在专用支路（某节点只承接部分品种）：按品种路径 + 共享节点产能 + 各品种需求上限计算最大可交付量；' +
    '不限品种的设备理论总产能仅供设备潜力参考，混线决策请以仿真结果为准。',
  min_fallback: '含 BOM/装配合流或拓扑退化：系统日产能回退为各工序日产能的最小值。',
  unavailable: '图谱中没有可统计的工序，无法计算系统日产能。',
  legacy: '该结果生成于混线产能口径修复之前，建议重新计算静态指标。',
};

/** 分品种明细下方的说明脚注 */
export const CAPACITY_MIX_FOOTNOTE =
  '混线约束口径：各品种只能在承接它的支路上流转，且受共享节点产能与自身需求上限约束；' +
  '因此专用支路的闲置产能不会被计入系统产能。设备理论总产能（不限品种）仅供潜力参考。';

export function capacityBasisLabel(basis?: string | null): string | null {
  if (!basis) return null;
  return CAPACITY_BASIS_LABELS[basis as CapacityBasis] ?? basis;
}

export function capacityBasisHint(basis?: string | null): string | undefined {
  if (!basis) return undefined;
  return CAPACITY_BASIS_HINTS[basis as CapacityBasis];
}
