import type { CapacityBasis } from '../types/vsm';

/** 主指标名称：静态指标区、对比表、仿真对照统一使用 */
export const DELIVERABLE_LABEL = '可交付量';

/**
 * 主指标固定说明文案（P0-5 锁定口径，与指标同批展示）。
 * 内容同时写明模型边界：不含供应商日供能力、换型波动、缓冲与在制品、欠交补交。
 */
export const DELIVERABLE_NOTE =
  '按当前需求结构计算：各品种只能在承接它的支路上流转，合流按 BOM 配比取料，共享节点按产能争用；' +
  '产能不足时按瓶颈分组同比例削减，不保主品种。' +
  '不含供应商日供能力、换型波动、缓冲与在制品、欠交补交。';

/** 设备理论总产能（诊断信息）说明 */
export const UNCONSTRAINED_HINT =
  '不限品种、未按需求结构约束的设备理论总产能，仅供判断设备潜力；' +
  '含合流/装配的图按各工序日产能最小值估算，通常高于实际可交付量。不用于交付决策。';

/** 对比表中出现旧口径结果时的提示（静态对比始终实时重算，仅在接口返回旧口径或缺失口径时出现） */
export const BASIS_INCOMPARABLE_NOTE =
  '各方案的可交付量口径不一致（含旧口径结果），数值不可直接比较；请重新计算静态指标后再对比。';

/**
 * 对比表中部分方案可交付量不可用时的提示。
 * 静态对比始终实时重算，口径只可能是「按需求结构」或「不可用」，这是唯一会触发的情形：
 * 方案没有工序节点，或工序周期 / 客户需求为 0，无法统计可交付量。
 */
export const BASIS_UNAVAILABLE_NOTE =
  '部分方案的可交付量不可用（没有工序节点，或工序周期、客户需求为 0），不能与其他方案直接比较；请先补齐后再对比。';

/** 主指标口径的短标签，用于静态指标区与对比表标注 */
export const CAPACITY_BASIS_LABELS: Record<CapacityBasis, string> = {
  demand_constrained: '按需求结构',
  network_max_flow: '旧口径 · 网络最大流',
  mix_constrained: '旧口径 · 混线约束',
  min_fallback: '旧口径 · 工序最小值',
  unavailable: '不可用',
  legacy: '旧口径结果',
};

/** 口径说明，鼠标悬停时展示 */
export const CAPACITY_BASIS_HINTS: Record<CapacityBasis, string> = {
  demand_constrained: DELIVERABLE_NOTE,
  network_max_flow: '该结果生成于「可交付量」口径之前（无品种路径约束的网络最大流），数值不可与新结果直接比较；请重新计算静态指标。',
  mix_constrained: '该结果生成于「可交付量」口径之前（混线约束旧算法），数值不可与新结果直接比较；请重新计算静态指标。',
  min_fallback: '该结果生成于「可交付量」口径之前（各工序日产能最小值），数值不可与新结果直接比较；请重新计算静态指标。',
  unavailable: '图谱中没有可统计的工序，无法计算可交付量。',
  legacy: '该结果生成于「可交付量」口径之前，数值不可与新结果直接比较；请重新计算静态指标。',
};

/** 是否为「可交付量」口径之前的旧结果（口径不可比） */
export function isLegacyCapacityBasis(basis?: string | null): boolean {
  if (!basis) return false;
  return basis !== 'demand_constrained' && basis !== 'unavailable';
}

export function capacityBasisLabel(basis?: string | null): string | null {
  if (!basis) return null;
  return CAPACITY_BASIS_LABELS[basis as CapacityBasis] ?? basis;
}

export function capacityBasisHint(basis?: string | null): string | undefined {
  if (!basis) return undefined;
  return CAPACITY_BASIS_HINTS[basis as CapacityBasis];
}
