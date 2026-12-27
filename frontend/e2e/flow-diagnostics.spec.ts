import { expect, test, type Page } from '@playwright/test';
import { SEED_PROJECT, openApp, openProject, uniqueName } from './helpers';

const nav = (page: Page) => page.getByRole('navigation', { name: '主模块导航' });

const cardWithHeading = (page: Page, name: string) =>
  page.locator('.card-block').filter({ has: page.getByRole('heading', { name }) });

interface SeedSource {
  projectId: string;
  source: {
    graph: {
      nodes: Array<{ id: string; type: string; data?: Record<string, unknown> }>;
      edges: unknown[];
    };
    customer_demand_per_day: number;
    available_time_sec_per_day: number;
  };
}

/** 读取示例项目的工程 ID 与首个方案（现状图）详情 */
async function loadSeedSource(page: Page): Promise<SeedSource> {
  const projects = (await (await page.request.get('/api/projects')).json()) as Array<{
    id: string;
    name: string;
    alternatives: Array<{ id: string }>;
  }>;
  const project = projects.find((p) => p.name === SEED_PROJECT);
  if (!project) throw new Error('示例项目不存在');
  const source = (await (
    await page.request.get(`/api/alternatives/${project.alternatives[0].id}`)
  ).json()) as SeedSource['source'];
  return { projectId: project.id, source };
}

/** 用改造后的图谱新建方案，返回方案 ID */
async function createAlt(
  page: Page,
  projectId: string,
  name: string,
  graph: unknown,
  source: SeedSource['source'],
): Promise<string> {
  const resp = await page.request.post(`/api/projects/${projectId}/alternatives`, {
    data: {
      name,
      graph,
      customer_demand_per_day: source.customer_demand_per_day,
      available_time_sec_per_day: source.available_time_sec_per_day,
    },
  });
  expect(resp.status()).toBe(201);
  return ((await resp.json()) as { id: string }).id;
}

test.describe('流动诊断（工厂物理学 V1.1.1）', () => {
  test('无仿真记录时按静态估算口径展示，守恒与利特尔检验均标记为未检验', async ({ page }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);
    await nav(page).getByRole('button', { name: '流动诊断' }).click();

    await expect(page.getByRole('heading', { name: '流动诊断' })).toBeVisible();
    await expect(page.getByText('静态估算口径（尚无仿真记录）')).toBeVisible();
    // 主界面只给业务说明，具体推算公式收进「查看技术细节」折叠区（审核 T1.16）
    await expect(page.getByText(/当前为静态估算口径：在机件与流动时间按当前画布参数推算/)).toBeVisible();
    await expect(page.getByText(/静态估算：在机件按/)).toHaveCount(0);
    await page.getByRole('button', { name: '查看技术细节' }).click();
    await expect(page.getByText(/静态估算：在机件按/)).toBeVisible();

    // 流动时间按量级自动带单位（秒 / 分钟 / 小时 / 天），不再固定显示为天
    await expect(page.locator('.sim-stat-card', { hasText: '平均流动时间' })).toContainText(
      /秒|分钟|小时|天/,
    );

    await expect(cardWithHeading(page, '流量守恒检验')).toContainText('未检验');
    await expect(cardWithHeading(page, '利特尔法则自检')).toContainText('未检验');
  });

  test('运行仿真后切到仿真实测口径，切换边界不残留旧结果', async ({ page }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);

    // 从首次诊断请求里取出当前方案的 ID（与界面选中的方案一致）
    const firstRequest = page.waitForRequest(
      (req) => req.method() === 'POST' && req.url().includes('/flow-diagnostics'),
    );
    await nav(page).getByRole('button', { name: '流动诊断' }).click();
    const altId = new URL((await firstRequest).url()).pathname.split('/')[3];
    await expect(page.getByText('静态估算口径（尚无仿真记录）')).toBeVisible();

    const sim = await page.request.post(`/api/alternatives/${altId}/simulate`, {
      data: { sim_days: 6, warmup_days: 1, replications: 2, base_seed: 42 },
    });
    expect(sim.status()).toBe(201);
    const runId = (await sim.json()).id as string;

    try {
      await page.getByRole('button', { name: '重新计算' }).click();
      await expect(page.getByText('仿真实测口径')).toBeVisible();

      const balanceCard = cardWithHeading(page, '流量守恒检验');
      await expect(balanceCard).toBeVisible();
      await expect(balanceCard).toContainText(/守恒|未检验/);
      await expect(cardWithHeading(page, '利特尔法则自检')).toBeVisible();

      // 技术细节里的守恒明细：期初 + 流入 − 合格流出 − 报废流出 = 期末
      await page.getByRole('button', { name: '查看技术细节' }).click();
      await expect(page.getByText('流量守恒明细')).toBeVisible();
      await expect(page.getByText('利特尔检验明细')).toBeVisible();

      // 切换计量边界后只展示新边界的结果，不残留制造边界的数据
      await page.getByRole('button', { name: '交付边界' }).click();
      // 边界全称同时出现在顶部徽标与「查看技术细节」的计量边界单元格里，这里只看顶部徽标
      await expect(
        page.locator('.snapshot-bar .vsm-badge', { hasText: '交付边界（供应商入库 → 客户发货）' }),
      ).toBeVisible();
      await expect(page.getByText('制造边界（首道工序入口 → 末端工序出口）')).toHaveCount(0);
    } finally {
      // 清理本次用例产生的仿真记录，避免影响其他用例
      await page.request.delete(`/api/simulations/${runId}`);
    }
  });

  test('零 CT 仿真被拒（400）；良率 0 或报废率 100% 的工序静态产能按 0 计（P1-06）', async ({
    page,
  }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);

    const projects = (await (await page.request.get('/api/projects')).json()) as Array<{
      id: string;
      name: string;
      alternatives: Array<{ id: string }>;
    }>;
    const project = projects.find((p) => p.name === SEED_PROJECT);
    if (!project) throw new Error('示例项目不存在');
    const source = (await (
      await page.request.get(`/api/alternatives/${project.alternatives[0].id}`)
    ).json()) as {
      graph: {
        nodes: Array<{ id: string; type: string; data?: Record<string, unknown> }>;
        edges: unknown[];
      };
      customer_demand_per_day: number;
      available_time_sec_per_day: number;
    };

    const patchedGraph = (patch: (data: Record<string, unknown>) => void) => {
      const graph = JSON.parse(JSON.stringify(source.graph)) as typeof source.graph;
      const proc = graph.nodes.find((n) => n.type === 'process');
      if (!proc?.data) throw new Error('示例图谱没有加工工序');
      // 单品种示例图没有 productEntries；若存在则一并清掉，避免按品种条目回退成有效 CT / 良率
      delete proc.data.productEntries;
      patch(proc.data);
      return graph;
    };

    const createAlt = async (name: string, graph: unknown): Promise<string> => {
      const resp = await page.request.post(`/api/projects/${project.id}/alternatives`, {
        data: {
          name,
          graph,
          customer_demand_per_day: source.customer_demand_per_day,
          available_time_sec_per_day: source.available_time_sec_per_day,
        },
      });
      expect(resp.status()).toBe(201);
      return ((await resp.json()) as { id: string }).id;
    };

    const zeroCtId = await createAlt(
      uniqueName('E2E 零CT'),
      patchedGraph((d) => {
        d.cycleTimeSec = 0;
      }),
    );
    const zeroYieldId = await createAlt(
      uniqueName('E2E 良率0'),
      patchedGraph((d) => {
        d.yieldPct = 0;
      }),
    );
    const scrapId = await createAlt(
      uniqueName('E2E 报废100'),
      patchedGraph((d) => {
        d.scrapRatePct = 100;
      }),
    );
    try {
      const simResp = await page.request.post(`/api/alternatives/${zeroCtId}/simulate`, {
        data: { sim_days: 3, warmup_days: 1, replications: 1, base_seed: 42 },
      });
      expect(simResp.status()).toBe(400);

      for (const altId of [zeroYieldId, scrapId]) {
        const diagResp = await page.request.post(`/api/alternatives/${altId}/flow-diagnostics`, {
          data: { boundary: 'manufacturing' },
        });
        expect(diagResp.status()).toBe(200);
        const body = (await diagResp.json()) as { core: { rb_per_day: number } };
        expect(body.core.rb_per_day).toBe(0);
      }
    } finally {
      for (const altId of [zeroCtId, zeroYieldId, scrapId]) {
        await page.request.delete(`/api/alternatives/${altId}`);
      }
    }
  });

  test('排队估算公式与英文符号收进「查看技术细节」，主界面只留业务说明（P2-01）', async ({ page }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);
    await nav(page).getByRole('button', { name: '流动诊断' }).click();
    await expect(page.getByRole('heading', { name: '流动诊断' })).toBeVisible();

    // 折叠区外不得出现完整 CT_q 表达式
    await expect(page.getByText(/CT_q ≈/)).toHaveCount(0);
    await page.getByRole('button', { name: '查看技术细节' }).click();
    await expect(page.getByText(/CT_q ≈/)).toBeVisible();
    await expect(page.getByText('排队估算表达式')).toBeVisible();
  });

  test('受限拓扑（返工环）：不给建议子段按钮，改为中文说明（P1-04）', async ({ page }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);
    const { projectId, source } = await loadSeedSource(page);

    const graph = JSON.parse(JSON.stringify(source.graph)) as typeof source.graph;
    const procs = graph.nodes.filter((n) => n.type === 'process');
    if (procs.length < 2) throw new Error('示例图谱工序不足');
    graph.edges.push({
      id: 'e-e2e-rework',
      source: procs[procs.length - 1].id,
      target: procs[0].id,
      type: 'vsmEdge',
      data: { flowKind: 'push', label: '返工' },
    });

    const name = uniqueName('E2E 返工环');
    const altId = await createAlt(page, projectId, name, graph, source);
    try {
      // 通过接口新建的方案不会进入前端已缓存的方案列表，刷新后才会出现在面包屑菜单里
      await page.reload();
      await openApp(page);
      await page.locator('.crumb-alt-btn').click();
      await page.getByRole('menuitem', { name: new RegExp(name) }).click();
      await nav(page).getByRole('button', { name: '流动诊断' }).click();

      await expect(
        page.getByText('当前拓扑不适合套用单品种串联基准，基准对照已收起。'),
      ).toBeVisible();
      // 环上节点不得作为建议子段：既没有按钮，也给出明确中文说明
      await expect(page.getByRole('button', { name: '改用建议的串联子段' })).toHaveCount(0);
      await expect(page.getByText(/不存在可直接套用单品种串联基准的子段/)).toBeVisible();
    } finally {
      await page.request.delete(`/api/alternatives/${altId}`);
    }
  });

  test('受限拓扑（并行分支不对称）：建议子段经复核可用，切换后不再受限也不再出现按钮（P1-04）', async ({
    page,
  }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);
    const { projectId, source } = await loadSeedSource(page);

    const graph = JSON.parse(JSON.stringify(source.graph)) as typeof source.graph;
    const procs = graph.nodes.filter((n) => n.type === 'process');
    const customer = graph.nodes.find((n) => n.type === 'customer');
    if (procs.length < 2 || !customer) throw new Error('示例图谱结构不符合预期');
    const side = JSON.parse(JSON.stringify(procs[0])) as (typeof procs)[number];
    side.id = 'proc-e2e-side';
    side.data = { ...(side.data ?? {}), label: 'E2E 旁路', cycleTimeSec: 500 };
    graph.nodes.push(side);
    graph.edges.push(
      {
        id: 'e-e2e-side-in',
        source: procs[0].id,
        target: side.id,
        type: 'vsmEdge',
        data: { flowKind: 'push', label: '' },
      },
      {
        id: 'e-e2e-side-out',
        source: side.id,
        target: customer.id,
        type: 'vsmEdge',
        data: { flowKind: 'push', label: '' },
      },
    );

    const name = uniqueName('E2E 旁路分支');
    const altId = await createAlt(page, projectId, name, graph, source);
    try {
      // 通过接口新建的方案不会进入前端已缓存的方案列表，刷新后才会出现在面包屑菜单里
      await page.reload();
      await openApp(page);
      await page.locator('.crumb-alt-btn').click();
      await page.getByRole('menuitem', { name: new RegExp(name) }).click();
      await nav(page).getByRole('button', { name: '流动诊断' }).click();

      const restrictedBanner = page.getByText('当前拓扑不适合套用单品种串联基准，基准对照已收起。');
      await expect(restrictedBanner).toBeVisible();
      const suggestBtn = page.getByRole('button', { name: '改用建议的串联子段' });
      await expect(suggestBtn).toBeVisible();
      await expect(page.getByText(/已按真实子边界复核为可用/)).toBeVisible();

      await suggestBtn.click();
      // 复核通过的子段：切换后不再受限，同一按钮也不会再次出现（无死循环）
      await expect(restrictedBanner).toHaveCount(0);
      await expect(suggestBtn).toHaveCount(0);
    } finally {
      await page.request.delete(`/api/alternatives/${altId}`);
    }
  });
});
