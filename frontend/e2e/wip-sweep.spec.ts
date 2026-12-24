import { expect, test, type Locator, type Page } from '@playwright/test';
import { SEED_PROJECT, openApp, openProject } from './helpers';

const nav = (page: Page) => page.getByRole('navigation', { name: '主模块导航' });

/** WIP 控投实验卡片（流动诊断页） */
const sweepCard = (page: Page): Locator =>
  page
    .locator('.card-block')
    .filter({ has: page.getByRole('heading', { name: 'WIP 控投实验（CONWIP 扫描）' }) });

interface SweepPoint {
  wip_cap: number;
  avg_wip_observed: number;
  stalled: boolean;
  final_delivery_rate_cohort_pct?: number | null;
  backorder_clear_rate_pct?: number | null;
  backorder_incomplete?: boolean;
}

interface SweepResult {
  boundary: string;
  points: SweepPoint[];
  recommendation: {
    target_achievable: boolean;
    wip_cap_low: number | null;
    wip_cap_high: number | null;
    target_final_delivery_rate_pct?: number | null;
    backorder_grace_days?: number | null;
    min_backorder_clear_rate_pct?: number | null;
  };
}

interface SweepJob {
  job_id: string;
  status: 'pending' | 'running' | 'completed' | 'cancelled' | 'failed';
  result: SweepResult | null;
}

interface AlternativeDetail {
  id: string;
  name: string;
  description: string;
  is_main: boolean;
  graph: { nodes: Array<{ data?: Record<string, unknown> }> };
}

/** 轻量配置：2 个扫描点 × 2 次复制 × 6 天，用于快速走通流程 */
async function fillLightConfig(card: Locator): Promise<void> {
  await card.getByLabel('仿真天数').fill('6');
  await card.getByLabel('预热天数').fill('1');
  await card.getByLabel('蒙特卡洛次数').fill('2');
  await card.getByLabel(/WIP 上限扫描点/).fill('2, 8');
}

/** 重负载配置：10 个扫描点 × 30 次复制 × 90 天，保证「运行中」的时间窗足够长 */
async function fillHeavyConfig(card: Locator): Promise<void> {
  await card.getByLabel('仿真天数').fill('90');
  await card.getByLabel('预热天数').fill('3');
  await card.getByLabel('蒙特卡洛次数').fill('30');
  await card.getByLabel(/WIP 上限扫描点/).fill('1,2,3,4,5,6,7,8,9,10');
}

/** 点击「开始 WIP 扫描」并返回后端作业 ID */
async function startSweep(page: Page, card: Locator): Promise<string> {
  const startedResp = page.waitForResponse(
    (r) => r.url().includes('/wip-sweep/jobs') && r.request().method() === 'POST',
  );
  await card.getByRole('button', { name: '开始 WIP 扫描' }).click();
  const body = (await (await startedResp).json()) as SweepJob;
  return body.job_id;
}

/** 直接问后端作业状态，轮询到终态（不依赖界面轮询节奏） */
async function waitJobDone(page: Page, jobId: string): Promise<SweepJob> {
  for (let i = 0; i < 120; i += 1) {
    const job = (await (await page.request.get(`/api/wip-sweep-jobs/${jobId}`)).json()) as SweepJob;
    if (job.status !== 'pending' && job.status !== 'running') return job;
    await page.waitForTimeout(500);
  }
  throw new Error(`扫描作业 ${jobId} 未在预期时间内结束`);
}

function resultOf(job: SweepJob): SweepResult {
  if (!job.result) throw new Error('作业没有结果');
  return job.result;
}

/** 打开示例项目的「流动诊断」模块，返回 WIP 控投实验卡片与当前方案 ID */
async function openSweepPanel(page: Page): Promise<{ card: Locator; altId: string }> {
  await openApp(page);
  await openProject(page, SEED_PROJECT);
  const diagResp = page.waitForResponse((r) => r.url().includes('/flow-diagnostics'));
  await nav(page).getByRole('button', { name: '流动诊断' }).click();
  const altId = /alternatives\/([^/]+)\/flow-diagnostics/.exec((await diagResp).url())?.[1] ?? '';
  expect(altId).not.toBe('');
  const card = sweepCard(page);
  await expect(card).toBeVisible();
  return { card, altId };
}

test('扫描 → 结果表与同图 → 一键建方案（源方案不变，用后删除新方案）', async ({ page }) => {
  const { card, altId } = await openSweepPanel(page);
  await fillLightConfig(card);

  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
  await expect(card.locator('.chart-box')).toBeVisible();

  const result = resultOf(await waitJobDone(page, jobId));
  expect(result.boundary).toBe('manufacturing');
  expect(result.points.map((p) => p.wip_cap)).toEqual([2, 8]);

  await expect(card.locator('tbody tr')).toHaveCount(2);
  await expect(card.getByRole('columnheader', { name: 'WIP 上限' })).toBeVisible();
  await expect(card.getByText(/推荐 WIP 上限区间|当前扫描范围内无法达标/)).toBeVisible();

  // 模式与横轴切换不报错
  await card.getByRole('button', { name: '流动时间 – 在制品' }).click();
  await card.getByRole('button', { name: '吞吐 – 在制品' }).click();
  await card.getByRole('button', { name: '切换为全量程' }).click();
  await card.getByRole('button', { name: '切换为扫描范围' }).click();

  // 一键建方案：只在可达标时出现；用后删除，避免影响其他用例
  const applyBtn = card.getByRole('button', { name: /按上限 \d+ 件创建方案/ });
  await expect(applyBtn).toBeVisible();
  const createdName = await card.getByLabel('新方案名称').inputValue();
  const sourceBefore = (await (
    await page.request.get(`/api/alternatives/${altId}`)
  ).json()) as AlternativeDetail;

  const applyResp = page.waitForResponse(
    (r) => r.url().includes('/wip-sweep/apply-candidate') && r.request().method() === 'POST',
  );
  await card.getByLabel('改善说明（可选）').fill('E2E 临时验证');
  await applyBtn.click();
  const created = (await (await applyResp).json()) as AlternativeDetail;
  try {
    expect(created.id).not.toBe(altId);
    expect(created.name).toBe(createdName);
    expect(created.is_main).toBe(false);
    // 用户说明优先于自动生成的建议说明
    expect(created.description).toBe('E2E 临时验证');
    await expect(card.getByText(new RegExp(`已创建方案「${createdName}」`))).toBeVisible({
      timeout: 30_000,
    });

    // 推荐上限写入制造边界内看板/缓冲的建议属性（wipCapSuggestion = { wipCapUnits, note }）
    const detail = (await (
      await page.request.get(`/api/alternatives/${created.id}`)
    ).json()) as AlternativeDetail;
    const suggested = detail.graph.nodes.filter((n) => {
      const hint = n.data?.wipCapSuggestion as { wipCapUnits?: number } | undefined;
      return typeof hint?.wipCapUnits === 'number';
    });
    expect(suggested.length).toBeGreaterThan(0);
    expect(
      suggested.every(
        (n) =>
          (n.data?.wipCapSuggestion as { wipCapUnits: number }).wipCapUnits ===
          result.recommendation.wip_cap_low,
      ),
    ).toBe(true);

    // 源方案完全不变
    const sourceAfter = (await (
      await page.request.get(`/api/alternatives/${altId}`)
    ).json()) as AlternativeDetail;
    expect(sourceAfter.description).toBe(sourceBefore.description);
    expect(sourceAfter.graph).toEqual(sourceBefore.graph);
  } finally {
    await page.request.delete(`/api/alternatives/${created.id}`);
  }
});

test('非法扫描点被前端拦截；运行中可取消', async ({ page }) => {
  const { card } = await openSweepPanel(page);

  await card.getByLabel(/WIP 上限扫描点/).fill('1.9');
  await expect(card.getByText('扫描点「1.9」不是整数（需为 1 ~ 1000000 的整数）')).toBeVisible();
  await expect(card.getByRole('button', { name: '开始 WIP 扫描' })).toBeDisabled();

  await fillHeavyConfig(card);
  const jobId = await startSweep(page, card);
  await expect(card.getByRole('button', { name: '取消扫描' })).toBeVisible({ timeout: 30_000 });
  await card.getByRole('button', { name: '取消扫描' }).click();
  await expect(card.getByText('扫描已取消，可调整配置后重新开始。')).toBeVisible({ timeout: 60_000 });

  const job = await waitJobDone(page, jobId);
  expect(job.status).toBe('cancelled');
});

test('切换方案会清空结果并尽力取消旧作业', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillHeavyConfig(card);
  const jobId = await startSweep(page, card);
  await expect(card.getByRole('button', { name: '取消扫描' })).toBeVisible({ timeout: 30_000 });

  // 切到另一个方案
  await page.locator('.crumb-alt-btn').click();
  await page.getByRole('menuitem', { name: /未来图/ }).click();

  await expect(card.getByRole('button', { name: '开始 WIP 扫描' })).toBeVisible();
  await expect(card.getByRole('button', { name: '取消扫描' })).toHaveCount(0);
  await expect(card.getByRole('table')).toHaveCount(0);

  const job = await waitJobDone(page, jobId);
  expect(job.status).toBe('cancelled');
});

test('启动响应返回前卸载：响应到达后补发取消', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillHeavyConfig(card);

  // 扣住启动请求的响应，模拟「服务端已接受作业、响应仍在返回途中」
  const pattern = '**/api/alternatives/*/wip-sweep/jobs';
  let release = () => {};
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  let intercepted = false;
  let jobId = '';
  await page.route(pattern, async (route) => {
    if (route.request().method() !== 'POST') {
      await route.continue();
      return;
    }
    intercepted = true;
    await gate;
    const response = await route.fetch();
    jobId = ((await response.json()) as SweepJob).job_id;
    await route.fulfill({ response });
  });

  try {
    await card.getByRole('button', { name: '开始 WIP 扫描' }).click();
    await expect.poll(() => intercepted, { timeout: 15_000 }).toBe(true);

    // 响应还没回来就切换方案：面板卸载，卸载清理此时还拿不到作业 ID
    await page.locator('.crumb-alt-btn').click();
    await page.getByRole('menuitem', { name: /未来图/ }).click();
    await expect(card.getByRole('button', { name: '开始 WIP 扫描' })).toBeVisible();

    release();
    await expect.poll(() => jobId, { timeout: 30_000 }).not.toBe('');
    const job = await waitJobDone(page, jobId);
    expect(job.status).toBe('cancelled');
  } finally {
    release();
    await page.unroute(pattern);
  }
});

test('悬停扫描点：提示含扫描上限与 95% 置信区间', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillLightConfig(card);
  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });

  const result = resultOf(await waitJobDone(page, jobId));
  const rec = result.recommendation;
  const first = result.points[0];
  // 与组件一致：扫描范围横轴上限 = max(扫描点实测平均 WIP, 推荐区间) × 1.25
  const scanMaxX = Math.max(
    ...result.points.map((p) => p.avg_wip_observed),
    rec.wip_cap_low ?? 0,
    rec.wip_cap_high ?? 0,
  );
  const xMax = Math.max(1, scanMaxX * 1.25);

  const chartBox = card.locator('.chart-box');
  await expect(chartBox).toBeVisible();
  // 等图表动画结束再悬停，避免提示框还没绑定
  await page.waitForTimeout(1500);
  const box = await chartBox.boundingBox();
  if (!box) throw new Error('图表容器不可见');
  // 网格：left 60 / right 24 / top 56 / bottom 44（见 WipSweepPanel 的 grid 配置）
  await page.mouse.move(
    box.x + 60 + (first.avg_wip_observed / xMax) * (box.width - 84),
    box.y + 56 + (box.height - 100) * 0.5,
  );
  await expect(card.getByText(/95% 置信区间：/)).toBeVisible();
  await expect(card.getByText(new RegExp(`上限 ${first.wip_cap} 件`))).toBeVisible();
});

test('非制造边界时提示按制造边界扫描且不叠加现状点', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await expect(card.getByText(/当前诊断边界不是制造边界/)).toHaveCount(0);

  await page.getByRole('button', { name: '交付边界' }).click();
  await expect(card.getByText(/当前诊断边界不是制造边界/)).toBeVisible();
  await expect(card.getByText(/也不叠加当前边界的现状点/)).toBeVisible();
});

test('补交口径目标：展开口径参数 → 结果表新增两列与欠交未清徽标', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillLightConfig(card);

  // 默认不启用：口径参数隐藏
  await expect(card.getByLabel('补交宽限期（天）')).toHaveCount(0);
  await expect(card.getByLabel('最低欠交完成率（%）')).toHaveCount(0);

  // 填写目标后展开口径参数与口径说明
  await card.getByLabel('目标补交口径达成率（%，可空）').fill('90');
  await expect(card.getByLabel('补交宽限期（天）')).toBeVisible();
  await expect(card.getByLabel('最低欠交完成率（%）')).toBeVisible();
  await expect(card.locator('p.muted-note', { hasText: '宽限期队列' })).toBeVisible();

  // 宽限期不小于统计窗口（6 − 1 = 5 天）时前端拦截
  await card.getByLabel('补交宽限期（天）').fill('5');
  await expect(card.getByText(/补交宽限期必须小于统计窗口/)).toBeVisible();
  await expect(card.getByRole('button', { name: '开始 WIP 扫描' })).toBeDisabled();
  await card.getByLabel('补交宽限期（天）').fill('1');

  // 门槛放到 100%：只要有欠交未全部补完就会被打上「欠交未清」
  await card.getByLabel('最低欠交完成率（%）').fill('100');

  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
  const result = resultOf(await waitJobDone(page, jobId));

  expect(result.recommendation.target_final_delivery_rate_pct).toBe(90);
  expect(result.recommendation.backorder_grace_days).toBe(1);
  expect(result.recommendation.min_backorder_clear_rate_pct).toBe(100);
  for (const p of result.points) {
    expect(typeof p.final_delivery_rate_cohort_pct).toBe('number');
    expect(typeof p.backorder_clear_rate_pct).toBe('number');
  }

  await expect(card.getByRole('columnheader', { name: '补交口径达成率' })).toBeVisible();
  await expect(card.getByRole('columnheader', { name: '欠交完成率' })).toBeVisible();
  await expect(card.getByText(/补交口径达成率 ≥ 90\.0%/)).toBeVisible();

  // 徽标数量与后端标记一致；低上限点欠交未清时不进推荐区间
  const incomplete = result.points.filter((p) => p.backorder_incomplete).length;
  expect(incomplete).toBeGreaterThan(0);
  await expect(card.getByText('欠交未清', { exact: true })).toHaveCount(incomplete);
  const low = result.recommendation.wip_cap_low;
  const incompleteCaps = result.points.filter((p) => p.backorder_incomplete).map((p) => p.wip_cap);
  if (low !== null) expect(incompleteCaps).not.toContain(low);
});
