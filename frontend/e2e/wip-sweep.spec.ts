import { expect, test, type Locator, type Page } from '@playwright/test';
import { SEED_PROJECT, openApp, openProject, uniqueName } from './helpers';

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
  th_ci95?: number | null;
  ct_ci95_days?: number | null;
  final_delivery_rate_cohort_pct?: number | null;
  backorder_clear_rate_pct?: number | null;
  backorder_incomplete?: boolean;
  service_level_pct?: number;
  sustained_capacity_warning?: boolean;
  // Batch C（R2-02）：后端统一判定与未通过原因，前端直接消费
  meets_targets?: boolean | null;
  reject_reason?: string | null;
  ct_sample_scope?: 'good_only' | 'all_exits_fallback' | 'none';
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
  // 整改 A4（P0-02）：示例项目瓶颈有效产能 r_b ≈ 341.5 件/天，只覆盖 85.4% 的 400 件/天需求。
  // 默认 95% 目标会被稳态护栏判为「吃老本假达标」而不再给出推荐（见下一条用例）。
  // 整改 C1（R2-01）起还要逐点核对「实测吞吐 ≥ 目标所需供给」：扫描点 8 的实测吞吐约 307 件/天，
  // 80% 目标需要 320 件/天，属于靠成品库存净消耗维持的假达标，不再给出推荐；
  // 这里把目标放到 70%（所需供给 280 件/天），让「可达标 → 一键建方案」链路仍被覆盖。
  await card.getByLabel('目标交付达成率（%）').fill('70');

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

test('单次复制：不显示 ± 0，提示无法估计 95% 置信区间（P2-02）', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await card.getByLabel('仿真天数').fill('6');
  await card.getByLabel('预热天数').fill('1');
  await card.getByLabel('蒙特卡洛次数').fill('1');
  await card.getByLabel(/WIP 上限扫描点/).fill('2, 8');

  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
  const result = resultOf(await waitJobDone(page, jobId));
  for (const p of result.points) {
    expect(p.th_ci95 ?? null).toBeNull();
    expect(p.ct_ci95_days ?? null).toBeNull();
  }

  // 提示可能同时出现在结果表上方的横幅与「口径提示」列表里，取第一个即可
  await expect(card.getByText(/无法估计 95% 置信区间/).first()).toBeVisible();
  // 表内既不显示「± 0」，也不画 95% 置信带（横幅文案本身提到「± 0」，因此把断言限定在表内）
  await expect(card.getByRole('table').getByText(/± 0/)).toHaveCount(0);
  await expect(card.getByText('95% 置信区间', { exact: true })).toHaveCount(0);
});

test('稳态产能不足：窗口内看似达标也不给推荐，并提示成品净消耗（P0-02）', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillLightConfig(card);

  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
  const result = resultOf(await waitJobDone(page, jobId));
  expect(result.recommendation.target_achievable).toBe(false);
  expect(result.recommendation.wip_cap_low).toBeNull();
  expect(result.recommendation.wip_cap_high).toBeNull();

  // 原因必须点名成品净消耗与稳态产能覆盖比例
  await expect(card.getByText(/净消耗约/)).toBeVisible();
  await expect(card.getByText(/仅能长期覆盖约/)).toBeVisible();
  await expect(card.getByText('稳态产能不足', { exact: true })).not.toHaveCount(0);
  // 不给出推荐，也就不出现一键建方案
  await expect(card.getByRole('button', { name: /按上限 \d+ 件创建方案/ })).toHaveCount(0);
});

test('口径提示不暴露程序字段名；件/小时视图下说明单位同步换算（P2-01）', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillLightConfig(card);
  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
  await waitJobDone(page, jobId);

  const banned = [
    'avg_wip_observed',
    'service_level_pct',
    'final_delivery_rate_pct',
    'final_delivery_rate_cohort_pct',
    'proc_unit_factor',
    'th_mean',
    'ct_mean_days',
    'wip_cap_low',
    'wip_cap_high',
    'sustained_capacity_warning',
  ];
  const dayText = await card.innerText();
  for (const name of banned) {
    expect(dayText).not.toContain(name);
  }
  // 口径提示必须是业务中文表述
  await expect(card.getByText(/静态理想临界在制品/)).toBeVisible();

  // 件/小时视图：口径提示与推荐原因里的速率单位同步换算，不残留「件/天」
  await page.getByRole('button', { name: '件/小时' }).click();
  const hourText = await card.innerText();
  expect(hourText).not.toContain('件/天');
  await expect(card.getByRole('columnheader', { name: /吞吐（件\/小时）/ })).toBeVisible();
});


// ---------- Batch C（R2-01 / R2-02 / C6）：后端判定为唯一真源的三条端到端断言 ----------

/** 二审取证输入（output/verify_tmp/round2run/rate.json）：单站 CT 6 s、供应商每批 1 件/天、期初成品 23739 件 */
const RATE_GRAPH: unknown = {"nodes": [{"id": "sup", "type": "supplier", "position": {"x": 0.0, "y": 0.0}, "data": {"label": "sup", "deliveryFrequencyDays": 1, "batchSize": 1, "reliabilityPct": 100}}, {"id": "p1", "type": "process", "position": {"x": 100.0, "y": 0.0}, "data": {"label": "p1", "cycleTimeSec": 6, "changeoverTimeSec": 0, "batchSize": 1, "machines": 1, "operators": 0, "uptimePct": 100, "yieldPct": 100, "isValueAdding": true, "exitStrategy": "first_free"}}, {"id": "cust", "type": "customer", "position": {"x": 1000.0, "y": 0.0}, "data": {"label": "cust", "dailyDemand": 0.0}}, {"id": "fg", "type": "inventory", "position": {"x": 150.0, "y": 0.0}, "data": {"label": "fg", "quantity": 23739}}], "edges": [{"id": "e-sup-p1", "source": "sup", "target": "p1", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-last-cust", "source": "p1", "target": "fg", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "ff", "source": "fg", "target": "cust", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}]};

/** 二审取证输入（output/verify_tmp/round2run/serial5.json）：五站 360 s 串联、供应商每批 100 件、期初成品 600 件 */
const SERIAL5_GRAPH: unknown = {"nodes": [{"id": "sup", "type": "supplier", "position": {"x": 0.0, "y": 0.0}, "data": {"label": "sup", "deliveryFrequencyDays": 1, "batchSize": 100.0, "reliabilityPct": 100}}, {"id": "p1", "type": "process", "position": {"x": 100.0, "y": 0.0}, "data": {"label": "p1", "cycleTimeSec": 360, "changeoverTimeSec": 0, "batchSize": 1, "machines": 1, "operators": 0, "uptimePct": 100, "yieldPct": 100, "isValueAdding": true, "exitStrategy": "first_free"}}, {"id": "b1", "type": "inventory", "position": {"x": 150.0, "y": 0.0}, "data": {"label": "b1", "quantity": 0.0}}, {"id": "p2", "type": "process", "position": {"x": 100.0, "y": 0.0}, "data": {"label": "p2", "cycleTimeSec": 360, "changeoverTimeSec": 0, "batchSize": 1, "machines": 1, "operators": 0, "uptimePct": 100, "yieldPct": 100, "isValueAdding": true, "exitStrategy": "first_free"}}, {"id": "b2", "type": "inventory", "position": {"x": 150.0, "y": 0.0}, "data": {"label": "b2", "quantity": 0.0}}, {"id": "p3", "type": "process", "position": {"x": 100.0, "y": 0.0}, "data": {"label": "p3", "cycleTimeSec": 360, "changeoverTimeSec": 0, "batchSize": 1, "machines": 1, "operators": 0, "uptimePct": 100, "yieldPct": 100, "isValueAdding": true, "exitStrategy": "first_free"}}, {"id": "b3", "type": "inventory", "position": {"x": 150.0, "y": 0.0}, "data": {"label": "b3", "quantity": 0.0}}, {"id": "p4", "type": "process", "position": {"x": 100.0, "y": 0.0}, "data": {"label": "p4", "cycleTimeSec": 360, "changeoverTimeSec": 0, "batchSize": 1, "machines": 1, "operators": 0, "uptimePct": 100, "yieldPct": 100, "isValueAdding": true, "exitStrategy": "first_free"}}, {"id": "b4", "type": "inventory", "position": {"x": 150.0, "y": 0.0}, "data": {"label": "b4", "quantity": 0.0}}, {"id": "p5", "type": "process", "position": {"x": 100.0, "y": 0.0}, "data": {"label": "p5", "cycleTimeSec": 360, "changeoverTimeSec": 0, "batchSize": 1, "machines": 1, "operators": 0, "uptimePct": 100, "yieldPct": 100, "isValueAdding": true, "exitStrategy": "first_free"}}, {"id": "cust", "type": "customer", "position": {"x": 1000.0, "y": 0.0}, "data": {"label": "cust", "dailyDemand": 0.0}}, {"id": "fg", "type": "inventory", "position": {"x": 150.0, "y": 0.0}, "data": {"label": "fg", "quantity": 600}}], "edges": [{"id": "e-sup-p1", "source": "sup", "target": "p1", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-p1-b1", "source": "p1", "target": "b1", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-b1-p2", "source": "b1", "target": "p2", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-p2-b2", "source": "p2", "target": "b2", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-b2-p3", "source": "b2", "target": "p3", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-p3-b3", "source": "p3", "target": "b3", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-b3-p4", "source": "b3", "target": "p4", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-p4-b4", "source": "p4", "target": "b4", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-b4-p5", "source": "b4", "target": "p5", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "e-last-cust", "source": "p5", "target": "fg", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}, {"id": "ff", "source": "fg", "target": "cust", "sourceHandle": null, "targetHandle": null, "type": "vsmEdge", "data": {"flowKind": "push"}}]};

/** 通过 REST 在示例项目下新建一个自定义方案，返回方案 ID（用例结束前删除，避免污染其他用例） */
async function createAlternative(
  page: Page,
  name: string,
  graph: unknown,
  demandPerDay: number,
): Promise<string> {
  const projects = (await (await page.request.get('/api/projects')).json()) as Array<{
    id: string;
    name: string;
  }>;
  const seed = projects.find((p) => p.name === SEED_PROJECT);
  if (!seed) throw new Error('未找到示例项目');
  const resp = await page.request.post(`/api/projects/${seed.id}/alternatives`, {
    data: {
      name,
      graph,
      customer_demand_per_day: demandPerDay,
      available_time_sec_per_day: 28800,
    },
  });
  expect(resp.ok()).toBeTruthy();
  return ((await resp.json()) as AlternativeDetail).id;
}

/** 打开「流动诊断」并切换到指定方案，返回 WIP 控投实验卡片 */
async function openSweepPanelOn(page: Page, altName: string): Promise<Locator> {
  await openApp(page);
  await nav(page).getByRole('button', { name: '流动诊断' }).click();
  await page.locator('.crumb-alt-btn').click();
  await page.getByRole('menuitem', { name: altName, exact: true }).click();
  await expect(page.locator('.crumb-alt-btn')).toContainText(altName);
  const card = sweepCard(page);
  await expect(card).toBeVisible();
  return card;
}

test('一键建方案后无需刷新即可在方案菜单看到新方案（C6）', async ({ page }) => {
  const { card } = await openSweepPanel(page);
  await fillLightConfig(card);
  // 与上一条用例同口径：目标取 70%（所需供给 280 件/天 ≤ 扫描点 8 的实测吞吐约 307 件/天），
  // 否则 C1 逐点可持续供给护栏会正确地判为「靠成品库存净消耗的假达标」而不给推荐。
  await card.getByLabel('目标交付达成率（%）').fill('70');

  const jobId = await startSweep(page, card);
  await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
  const result = resultOf(await waitJobDone(page, jobId));
  expect(result.recommendation.target_achievable).toBe(true);

  const createdName = uniqueName('E2E免刷新可见');
  await card.getByLabel('新方案名称').fill(createdName);
  const applyResp = page.waitForResponse(
    (r) => r.url().includes('/wip-sweep/apply-candidate') && r.request().method() === 'POST',
  );
  await card.getByRole('button', { name: /按上限 \d+ 件创建方案/ }).click();
  const created = (await (await applyResp).json()) as AlternativeDetail;
  try {
    await expect(card.getByText(new RegExp(`已创建方案「${createdName}」`))).toBeVisible({
      timeout: 30_000,
    });
    // 不刷新页面：直接展开方案菜单就必须能看到刚建好的方案
    await page.locator('.crumb-alt-btn').click();
    await expect(page.getByRole('menuitem', { name: createdName, exact: true })).toBeVisible();
    await page.keyboard.press('Escape');
  } finally {
    await page.request.delete(`/api/alternatives/${created.id}`);
  }
});

test('94.996% 临界：展示 95.0% 仍判未达标，行状态与后端判定一致（R2-02）', async ({ page }) => {
  const altName = uniqueName('E2E-R2-02-临界');
  const altId = await createAlternative(page, altName, RATE_GRAPH, 2500);
  try {
    const card = await openSweepPanelOn(page, altName);
    await card.getByLabel('仿真天数').fill('10');
    await card.getByLabel('预热天数').fill('0');
    await card.getByLabel('蒙特卡洛次数').fill('1');
    await card.getByLabel(/WIP 上限扫描点/).fill('1, 2');
    await card.getByLabel('目标交付达成率（%）').fill('95');
    // 与二审取证参数一致：缺货即丢单（关闭欠交补交）
    await card.getByRole('checkbox', { name: /欠交补交/ }).uncheck();

    const jobId = await startSweep(page, card);
    await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
    const result = resultOf(await waitJobDone(page, jobId));

    expect(result.recommendation.target_achievable).toBe(false);
    expect(result.recommendation.wip_cap_low).toBeNull();
    for (const p of result.points) {
      expect(p.service_level_pct).toBe(95); // 展示值看似达标
      expect(p.meets_targets).toBe(false); // 后端按未舍入原值（23749/25000）判定
    }

    // 前端不再用舍入后的展示值重算：两行都必须是「未达标」，且不得出现「达标」
    await expect(card.getByText('未达标', { exact: true })).toHaveCount(result.points.length);
    await expect(card.getByText('达标', { exact: true })).toHaveCount(0);
    const firstRow = card.locator('tbody tr').first();
    await expect(firstRow.locator('td').nth(5)).toHaveText('95.0%');
    await expect(firstRow.getByText('未达标', { exact: true })).toHaveAttribute(
      'title',
      /94\.996%（23749\/25000）/,
    );
    await expect(card.getByRole('button', { name: /按上限 \d+ 件创建方案/ })).toHaveCount(0);
  } finally {
    await page.request.delete(`/api/alternatives/${altId}`);
  }
});

test('五站串联高成品库存：不得按上限 1 件推荐或建方案（R2-01）', async ({ page }) => {
  const altName = uniqueName('E2E-R2-01-五站');
  const altId = await createAlternative(page, altName, SERIAL5_GRAPH, 60);
  try {
    const card = await openSweepPanelOn(page, altName);
    await card.getByLabel('仿真天数').fill('5');
    await card.getByLabel('预热天数').fill('1');
    await card.getByLabel('蒙特卡洛次数').fill('1');
    await card.getByLabel(/WIP 上限扫描点/).fill('1,2,3,4,5');
    await card.getByLabel('目标交付达成率（%）').fill('95');
    await card.getByRole('checkbox', { name: /随机故障/ }).uncheck();
    await card.getByRole('checkbox', { name: /欠交补交/ }).uncheck();
    await card.getByRole('button', { name: /展开高级配置/ }).click();
    await card.getByLabel('CT 波动系数（CV）').fill('0');
    await card.getByLabel('随机种子').fill('83');

    const jobId = await startSweep(page, card);
    await expect(card.getByRole('table')).toBeVisible({ timeout: 90_000 });
    const result = resultOf(await waitJobDone(page, jobId));

    expect(result.recommendation.target_achievable).toBe(true);
    expect(result.recommendation.wip_cap_low).toBe(4);
    expect(result.recommendation.wip_cap_high).toBe(5);
    for (const cap of [1, 2, 3]) {
      const p = result.points.find((x) => x.wip_cap === cap);
      expect(p?.meets_targets).toBe(false);
      expect(p?.sustained_capacity_warning).toBe(true);
    }

    // 上限 1~3 件的制造吞吐只有 16/32/48 件/天，靠成品净消耗撑起 100% 交付率：
    // 必须标「未达标」+「短期耗库」，不得进推荐区间，也不得出现「按上限 1 件创建方案」
    await expect(card.getByText('未达标', { exact: true })).toHaveCount(3);
    await expect(card.getByText('短期耗库', { exact: true })).toHaveCount(3);
    await expect(card.getByRole('button', { name: /按上限 1 件创建方案/ })).toHaveCount(0);
    await expect(card.getByRole('button', { name: /按上限 4 件创建方案/ })).toBeVisible();
  } finally {
    await page.request.delete(`/api/alternatives/${altId}`);
  }
});
