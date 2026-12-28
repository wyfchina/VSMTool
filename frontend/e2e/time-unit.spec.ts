import { expect, test } from '@playwright/test';
import {
  addNodeAt,
  createBlankProject,
  nodeByLabel,
  nodeInspector,
  openApp,
  openProject,
  save,
  uniqueName,
} from './helpers';

test.describe('时间单位选择器', () => {
  test('工序秒族字段可切换单位录入，存储口径仍为秒且单位偏好存本地（#36 阶段 1）', async ({ page }) => {
    await openApp(page);

    // 用独立空白项目，避免改动示例项目参数影响其他用例
    const projectName = uniqueName('时间单位');
    await createBlankProject(page, projectName);
    const nodeLabel = uniqueName('E2E-时间单位');
    const node = await addNodeAt(page, '生产工序', { x: 400, y: 250 }, nodeLabel);
    await node.locator('.vsm-card-v2').click();
    await nodeInspector(page).getByRole('tab', { name: '产能与换型' }).click();

    // 默认单位为秒：标签与既有选择器完全一致
    const unitSelect = nodeInspector(page).getByLabel('周期 CT 单位');
    await expect(unitSelect).toHaveValue('sec');
    await expect(nodeInspector(page).getByLabel('周期 CT (秒)')).toBeVisible();

    // 切到分钟并录入 1.5 → 写回存储的必须是 90 秒
    await unitSelect.selectOption('min');
    const ctMin = nodeInspector(page).getByLabel('周期 CT (分钟)');
    await ctMin.fill('1.5');
    await ctMin.blur();
    await save(page);

    // 切回秒：显示 90，证明存储口径未变（仍是秒）
    await unitSelect.selectOption('sec');
    await expect(nodeInspector(page).getByLabel('周期 CT (秒)')).toHaveValue('90');

    // 单位偏好只存本地：刷新后仍是分钟，且按分钟展示
    await unitSelect.selectOption('min');
    await page.reload();
    await openApp(page);
    await openProject(page, projectName, 1);
    await nodeByLabel(page, nodeLabel).locator('.vsm-card-v2').click();
    await nodeInspector(page).getByRole('tab', { name: '产能与换型' }).click();
    await expect(nodeInspector(page).getByLabel('周期 CT 单位')).toHaveValue('min');
    await expect(nodeInspector(page).getByLabel('周期 CT (分钟)')).toHaveValue('1.5');

    // 清理临时项目
    const projects = await (await page.request.get('/api/projects')).json();
    const created = projects.find((p: { name: string }) => p.name === projectName);
    if (created) {
      const del = await page.request.delete(`/api/projects/${created.id}`);
      expect(del.status()).toBe(204);
    }
  });
});
