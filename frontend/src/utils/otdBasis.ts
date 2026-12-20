import type { OnTimeDeliveryBasis } from '../types/vsm';

/** 交付达成率（OTD）口径的短标签，用于表格单元格与表头标注 */
export const OTD_BASIS_LABELS: Record<OnTimeDeliveryBasis, string> = {
  lead_time_threshold: '阈值口径',
  fill_rate: '满足率口径',
  no_demand: '无需求事件',
  legacy: '旧口径结果',
};

/** 口径说明，鼠标悬停时展示 */
export const OTD_BASIS_HINTS: Record<OnTimeDeliveryBasis, string> = {
  lead_time_threshold:
    '客户节点配置了前置期阈值：需求被满足且前置期不超过阈值才计入按期；缺货需求计入分母。' +
    '未模拟欠交订单的后续补交，为按期需求满足表现的近似值。',
  fill_rate:
    '客户节点未配置前置期阈值：需求被即时满足即视为按期，此时准交率等于需求满足率；缺货需求计入分母。' +
    '未模拟欠交订单的后续补交，为按期需求满足表现的近似值。',
  no_demand: '统计期内没有客户需求事件，准交率记 100%，不代表实际交付表现。',
  legacy:
    '该结果生成于交付达成率口径修复之前，分母与判定规则与当前不同，建议重新运行仿真。',
};

/** 表格下方的口径说明脚注 */
export const OTD_BASIS_FOOTNOTE =
  '准交率 OTD 口径：阈值口径＝客户节点配置了前置期阈值，满足且前置期达标才算按期；' +
  '满足率口径＝未配置阈值，满足即按期（等于需求满足率）；无需求事件＝统计期内无客户需求。缺货需求一律计入分母。' +
  '当前内核不模拟欠交订单的后续补交，该指标为按期需求满足表现的近似值，不等同于面向客户的准交承诺。';

export function otdBasisLabel(basis?: string | null): string | null {
  if (!basis) return null;
  return OTD_BASIS_LABELS[basis as OnTimeDeliveryBasis] ?? basis;
}

export function otdBasisHint(basis?: string | null): string | undefined {
  if (!basis) return undefined;
  return OTD_BASIS_HINTS[basis as OnTimeDeliveryBasis];
}
