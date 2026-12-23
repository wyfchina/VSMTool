import { expect, test, type Page } from '@playwright/test';
import { SEED_PROJECT, openApp, openProject } from './helpers';

const nav = (page: Page) => page.getByRole('navigation', { name: '主模块导航' });

const cardWithHeading = (page: Page, name: string) =>
  page.locator('.card-block').filter({ has: page.getByRole('heading', { name }) });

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
});
