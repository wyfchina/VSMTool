import { expect, test } from '@playwright/test';
import { openApp, toast, uniqueName } from './helpers';

test.describe('资源设置 · 产品族', () => {
  test('新建产品族后可在同一弹窗内编辑名称与日需求并保存（#35）', async ({ page }) => {
    await openApp(page);

    await page.getByRole('button', { name: '资源设置（班次日历与产品族）' }).click();
    const modal = page.locator('.modal-card', { hasText: '项目班次日历与产品族管理' });
    await expect(modal).toBeVisible();
    await modal.getByRole('button', { name: /产品族与混线占比/ }).click();

    // 先新建一个未被引用的产品族（编辑入口与班次日历一致：卡片上的「编辑」按钮）
    const name = uniqueName('编辑用产品');
    const renamed = `${name}-改名`;
    const createForm = modal.locator('.res-mgr-create');
    await createForm.locator('label.field-row', { hasText: '产品名称' }).locator('input').fill(name);
    await createForm.locator('label.field-row', { hasText: 'SKU 编码' }).locator('input').fill('SKU-EDIT');
    await createForm.locator('label.field-row', { hasText: '日需求' }).locator('input').fill('120');
    await createForm.getByRole('button', { name: '添加产品族' }).click();
    await expect(toast(page, `已新增产品族「${name}」`)).toBeVisible();

    const item = modal.locator('.res-mgr-item', { hasText: name });
    await expect(item).toBeVisible();

    // 打开编辑卡：改名 + 改日需求后保存
    await item.getByRole('button', { name: '编辑' }).click();
    const editCard = modal.locator('.res-mgr-edit-card', { hasText: `正在编辑：${name}` });
    await expect(editCard).toBeVisible();
    await editCard.locator('label.field-row', { hasText: '产品名称' }).locator('input').fill(renamed);
    await editCard.locator('label.field-row', { hasText: '日需求' }).locator('input').fill('135');
    await editCard.getByRole('button', { name: '保存修改' }).click();

    await expect(toast(page, `已更新产品族「${renamed}」`)).toBeVisible();
    await expect(editCard).toBeHidden();
    const renamedItem = modal.locator('.res-mgr-item', { hasText: renamed });
    await expect(renamedItem).toBeVisible();
    await expect(renamedItem).toContainText('日需求 135 件');

    // 清理：未被引用的产品族可直接删除，不影响其他用例
    await renamedItem.getByTitle('删除产品族').click();
    await expect(toast(page, '已删除产品族')).toBeVisible();
    await expect(modal.locator('.res-mgr-item', { hasText: renamed })).toHaveCount(0);
  });
});
