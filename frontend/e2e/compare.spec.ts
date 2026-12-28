import { expect, test } from '@playwright/test';
import { openApp, toast, toolbar } from './helpers';

test.describe('多方案对比', () => {
  test('点击「切换编辑」后自动跳回价值流画布并提示已切换（#37）', async ({ page }) => {
    await openApp(page);

    const nav = page.getByRole('navigation', { name: '主模块导航' });
    const altCrumb = page.locator('.crumb-alt-btn');
    const currentName = (await altCrumb.locator('span').first().innerText()).trim();

    await nav.getByRole('button', { name: '多方案对比' }).click();
    await expect(toolbar(page)).toBeHidden();

    // 静态对比表（默认口径）加载完成后才有「切换编辑」按钮
    const rows = page.locator('.card-block table.data-table tbody tr');
    await expect(rows.first()).toBeVisible();

    // 优先挑一个不是当前方案的行，确保真的发生了切换
    const rowCount = await rows.count();
    let target = rows.first();
    for (let i = 0; i < rowCount; i += 1) {
      const row = rows.nth(i);
      const name = (await row.locator('td').first().locator('strong').innerText()).trim();
      if (name !== currentName) {
        target = row;
        break;
      }
    }
    const targetName = (await target.locator('td').first().locator('strong').innerText()).trim();

    await target.getByRole('button', { name: '切换编辑' }).click();

    // 切换成功后应回到画布、给出提示，且面包屑显示新方案
    await expect(toast(page, `已切换到方案「${targetName}」`)).toBeVisible();
    await expect(nav.getByRole('button', { name: '价值流画布' })).toHaveClass(/is-active/);
    await expect(toolbar(page)).toBeVisible();
    await expect(altCrumb).toContainText(targetName);
  });
});
