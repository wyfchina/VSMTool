import type { BackorderMode } from '../types/vsm';

/** 欠交模型口径的短标签，用于结果卡片与对比表标注 */
export const BACKORDER_MODE_LABELS: Record<BackorderMode, string> = {
  backorder: '欠交补交',
  lost_sales: '缺货丢单',
  legacy: '旧口径（无欠交模型）',
};

/** 口径说明，鼠标悬停时展示 */
export const BACKORDER_MODE_HINTS: Record<BackorderMode, string> = {
  backorder:
    '缺货需求不丢失，进入按品种先到先得的欠交队列；成品到货优先冲抵最早的欠交，再进入成品缓冲。' +
    '补交默认不计入按期满足率。',
  lost_sales: '本次运行关闭了欠交补交：缺货需求直接丢弃，不进入欠交队列，最终交付率等于按期满足率。',
  legacy: '该结果生成于欠交模型上线之前，不含欠交与最终交付率指标；请重新运行后再与其他结果对比。',
};

/** 仿真面板「欠交与补交」卡片下方的固定说明 */
export const BACKORDER_NOTE =
  '欠交补交：缺货需求进入按品种先到先得的欠交队列（不设优先级、不设上限），成品到货优先冲抵最早的欠交，再进入成品缓冲；' +
  '因此长期产能不足时，按期满足率与准交率会被旧欠交挤占而明显下降，' +
  '最终交付率＝（按期＋补交）/ 全部需求，才是与静态可交付量对拍的口径。' +
  '补交延迟＝原需求时刻到补交发运的等待时间。';

/** 仿真面板「欠交与补交」卡片在缺货丢单口径下的固定说明 */
export const BACKORDER_LOST_SALES_NOTE =
  '缺货丢单：本次运行关闭了欠交补交，缺货需求直接丢弃、不进入欠交队列，因此欠交各项恒为 0，最终交付率等于按期满足率。' +
  '该结果只用于与「欠交补交」口径做对照，两者不可直接比较；要评估长期产能不足下的交付表现，请在仿真配置中开启欠交补交后重新运行。';

/** 开关的悬停提示 */
export const BACKORDER_TOGGLE_HINT =
  '开启：缺货入队、到货优先补交（默认）。关闭：回到「缺货即丢单」模型，用于对比两种交付策略。';

/** 对比表中各方案欠交口径不一致时的提示 */
export const BACKORDER_INCOMPARABLE_NOTE =
  '各方案的欠交口径不一致（含旧口径结果或关闭了欠交补交），按期满足率与最终交付率不可直接比较；请用同一口径重新运行后再对比。';

/** 韧性面板欠交卡片下方的固定说明 */
export const BACKORDER_RESILIENCE_NOTE =
  '欠交清零天数＝扰动开始后，受扰情景的每日末欠交首次回到 0 所经过的天数；未清零时显示「未清零」。' +
  '欠交峰值取各次复制的均值。补交会拉长恢复时间（TTR），韧性评分仍按准交率降幅计算，口径未变。';

export function backorderModeLabel(mode?: string | null): string | null {
  if (!mode) return null;
  return BACKORDER_MODE_LABELS[mode as BackorderMode] ?? mode;
}

export function backorderModeHint(mode?: string | null): string | undefined {
  if (!mode) return undefined;
  return BACKORDER_MODE_HINTS[mode as BackorderMode];
}

/** 是否为欠交模型上线之前的旧结果 */
export function isLegacyBackorderMode(mode?: string | null): boolean {
  return !mode || mode === 'legacy';
}

/** 各方案欠交口径是否不一致（含缺省视为 legacy 的旧结果） */
export function backorderModesDiffer(modes: (string | null | undefined)[]): boolean {
  return new Set(modes.map((m) => m ?? 'legacy')).size > 1;
}

/** 数值格式化：旧结果（null/undefined）显示为「—」 */
export function fmtBackorder(value: number | null | undefined, digits = 1, suffix = ''): string {
  return typeof value === 'number' ? `${value.toFixed(digits)}${suffix}` : '—';
}
