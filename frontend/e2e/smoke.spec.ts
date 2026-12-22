import { expect, test } from '@playwright/test';
import {
  SEED_AS_IS_EDGES,
  SEED_AS_IS_NODES,
  SEED_PROJECT,
  createBlankProject,
  edges,
  nodes,
  openApp,
  openProject,
  palette,
  saveState,
  toolbar,
  uniqueName,
} from './helpers';

test.describe('冒烟', () => {
  test('应用启动后展示顶栏、画布工具条与元素库', async ({ page }) => {
    await openApp(page);

    await expect(page.locator('.top-header')).toBeVisible();
    await expect(page.getByRole('navigation', { name: '主模块导航' })).toBeVisible();
    await expect(toolbar(page)).toBeVisible();
    await expect(palette(page)).toBeVisible();
    await expect(page.locator('.react-flow__pane')).toBeVisible();
  });

  test('打开内置示例项目，画布节点与连线数量符合种子数据', async ({ page }) => {
    await openApp(page);
    await openProject(page, SEED_PROJECT);

    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
    await expect(edges(page)).toHaveCount(SEED_AS_IS_EDGES);
    await expect(saveState(page)).toHaveText('已保存');
  });

  test('新建空白项目后画布为空，六个模块页签均可切换', async ({ page }) => {
    await openApp(page);
    await createBlankProject(page, uniqueName('E2E-冒烟'));

    const nav = page.getByRole('navigation', { name: '主模块导航' });
    const tabs = [
      '节拍山积图',
      '信息流图 (VSM 4.0)',
      '多方案对比',
      '离散仿真 (DES)',
      '韧性扰动',
      '价值流画布',
    ];
    for (const label of tabs) {
      await nav.getByRole('button', { name: label }).click();
      await expect(nav.getByRole('button', { name: label })).toHaveClass(/is-active/);
      // 懒加载面板渲染后画布工具条应消失（仅画布页签有）
      if (label === '价值流画布') {
        await expect(toolbar(page)).toBeVisible();
      } else {
        await expect(toolbar(page)).toBeHidden();
      }
    }
  });
});
