/**
 * 时间单位选择器（#36 阶段 1–2：全部秒族录入字段）。
 *
 * 口径：录入与展示单位可在 秒 / 分钟 / 小时 / 天 之间切换，**存储口径不变**——写回图谱与后端的
 * 始终是秒；单位偏好只存本地（localStorage），不落库、不随项目导出。
 * 换算基准：1 分钟 = 60 秒，1 小时 = 3600 秒，1 天 = 24 小时 = 86400 秒（自然日，与每日有效工时无关）。
 */

export type TimeUnit = 'sec' | 'min' | 'hour' | 'day';

export const TIME_UNITS: { value: TimeUnit; label: string; sec: number }[] = [
  { value: 'sec', label: '秒', sec: 1 },
  { value: 'min', label: '分钟', sec: 60 },
  { value: 'hour', label: '小时', sec: 3600 },
  { value: 'day', label: '天', sec: 86400 },
];

/** 本地存储键前缀：每个字段一份单位偏好（如 `vsmtool:time-unit:cycleTimeSec`）。 */
const STORAGE_PREFIX = 'vsmtool:time-unit:';

export function isTimeUnit(raw: unknown): raw is TimeUnit {
  return TIME_UNITS.some((u) => u.value === raw);
}

export function unitSeconds(unit: TimeUnit): number {
  return TIME_UNITS.find((u) => u.value === unit)?.sec ?? 1;
}

export function unitLabel(unit: TimeUnit): string {
  return TIME_UNITS.find((u) => u.value === unit)?.label ?? '秒';
}

/** 秒 → 录入单位，仅用于展示；最多保留 4 位小数，避免浮点噪声（如 40 秒 → 0.6667 分钟）。 */
export function secToUnit(sec: number, unit: TimeUnit): number {
  const value = sec / unitSeconds(unit);
  return Math.round(value * 1e4) / 1e4;
}

/** 录入单位 → 秒，写回存储的唯一口径。 */
export function unitToSec(value: number, unit: TimeUnit): number {
  return value * unitSeconds(unit);
}

export function readTimeUnit(fieldKey: string, fallback: TimeUnit = 'sec'): TimeUnit {
  try {
    const raw = window.localStorage.getItem(STORAGE_PREFIX + fieldKey);
    return isTimeUnit(raw) ? raw : fallback;
  } catch {
    return fallback;
  }
}

export function writeTimeUnit(fieldKey: string, unit: TimeUnit): void {
  try {
    window.localStorage.setItem(STORAGE_PREFIX + fieldKey, unit);
  } catch {
    // 本地存储不可用时静默降级为默认单位（秒），不影响录入
  }
}
