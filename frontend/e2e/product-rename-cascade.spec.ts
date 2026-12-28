import { expect, test } from '@playwright/test';
import {
  addNodeAt,
  createBlankProject,
  nodeByLabel,
  nodeInspector,
  openApp,
  save,
  toast,
  uniqueName,
} from './helpers';

test.describe('资源设置 · 产品族改名引用迁移', () => {
  test('被节点引用的产品族改名：先弹 409 确认框，确认后 cascade 迁移节点引用（#35）', async ({ page }) => {
    await openApp(page);
    const projectName = uniqueName('改名迁移');
    await createBlankProject(page, projectName);

    // 1) 新建一个产品族
    await page.getByRole('button', { name: '资源设置（班次日历与产品族）' }).click();
    let modal = page.locator('.modal-card', { hasText: '项目班次日历与产品族管理' });
    await modal.getByRole('button', { name: /产品族与混线占比/ }).click();
    const name = uniqueName('迁移产品');
    const createForm = modal.locator('.res-mgr-create');
    await createForm
      .locator('label.field-row', { hasText: '产品名称' })
      .locator('input')
      .fill(name);
    await createForm.getByRole('button', { name: '添加产品族' }).click();
    await expect(toast(page, `已新增产品族「${name}」`)).toBeVisible();
    await modal.locator('button[title="关闭"]').first().click();

    // 2) 建工序节点并引用该产品族，落库保存
    const nodeLabel = uniqueName('E2E-迁移');
    const node = await addNodeAt(page, '生产工序', { x: 400, y: 250 }, nodeLabel);
    await node.locator('.vsm-card-v2').click();
    await nodeInspector(page)
      .locator('label.field-row', { hasText: '加工产品' })
      .locator('input')
      .fill(name);
    await save(page);

    // 3) 改名：仍被引用 → 409 确认框 → 同步引用并保存
    await page.getByRole('button', { name: '资源设置（班次日历与产品族）' }).click();
    modal = page.locator('.modal-card', { hasText: '项目班次日历与产品族管理' });
    await modal.getByRole('button', { name: /产品族与混线占比/ }).click();
    const item = modal.locator('.res-mgr-item', { hasText: name });
    await item.getByRole('button', { name: '编辑' }).click();
    const editCard = modal.locator('.res-mgr-edit-card', { hasText: `正在编辑：${name}` });
    const renamed = `${name}-改名`;
    await editCard
      .locator('label.field-row', { hasText: '产品名称' })
      .locator('input')
      .fill(renamed);
    await editCard.getByRole('button', { name: '保存修改' }).click();

    const dialog = page.locator('.rdx-dialog', { hasText: '产品族正在被引用' });
    await expect(dialog).toBeVisible();
    await dialog.getByRole('button', { name: '同步引用并保存' }).click();
    await expect(toast(page, `已更新产品族「${renamed}」并同步节点引用`)).toBeVisible();
    await expect(modal.locator('.res-mgr-item', { hasText: renamed })).toBeVisible();
    await modal.locator('button[title="关闭"]').first().click();

    // 4) 节点上的产品引用已被迁移（重新载入后检查器默认停在「产能与换型」，需切回「基本」）
    await nodeByLabel(page, nodeLabel).locator('.vsm-card-v2').click();
    await nodeInspector(page).getByRole('tab', { name: '基本' }).click();
    await expect(
      nodeInspector(page).locator('label.field-row', { hasText: '加工产品' }).locator('input')
    ).toHaveValue(renamed);

    // 清理临时项目
    const projects = await (await page.request.get('/api/projects')).json();
    const created = projects.find((p: { name: string }) => p.name === projectName);
    if (created) {
      const del = await page.request.delete(`/api/projects/${created.id}`);
      expect(del.status()).toBe(204);
    }
  });
});
