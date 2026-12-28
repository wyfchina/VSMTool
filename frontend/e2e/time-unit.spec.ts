import { expect, test } from '@playwright/test';
import {
  addNodeAt,
  createBlankProject,
  nodeByLabel,
  nodeInspector,
  openApp,
  openProject,
  save,
  toast,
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

  test('换型矩阵、多产品明细 CT 与其他节点类型秒族字段同样支持单位切换（#36 阶段 2）', async ({
    page,
  }) => {
    await openApp(page);
    const projectName = uniqueName('时间单位二');
    await createBlankProject(page, projectName);

    // 换型矩阵需要至少两个产品名，先在资源设置里补两个产品族
    await page.getByRole('button', { name: '资源设置（班次日历与产品族）' }).click();
    const resModal = page.locator('.modal-card', { hasText: '项目班次日历与产品族管理' });
    await resModal.getByRole('button', { name: /产品族与混线占比/ }).click();
    const createForm = resModal.locator('.res-mgr-create');
    for (const suffix of ['甲', '乙']) {
      const productName = uniqueName(`矩阵产品${suffix}`);
      await createForm.locator('label.field-row', { hasText: '产品名称' }).locator('input').fill(productName);
      await createForm.getByRole('button', { name: '添加产品族' }).click();
      await expect(toast(page, `已新增产品族「${productName}」`)).toBeVisible();
    }
    await resModal.locator('button[title="关闭"]').first().click();

    // 库存 / 缓冲：存储前的延期时间
    const invLabel = uniqueName('E2E-库存');
    const inv = await addNodeAt(page, '库存/缓冲', { x: 320, y: 220 }, invLabel);
    await inv.locator('.vsm-card-v2').click();
    const invUnit = nodeInspector(page).getByLabel('存储前的延期时间 单位');
    await expect(invUnit).toHaveValue('sec');
    await invUnit.selectOption('min');
    const delayMin = nodeInspector(page).getByLabel('存储前的延期时间 (分钟)');
    await delayMin.fill('2');
    await delayMin.blur();
    await invUnit.selectOption('sec');
    await expect(nodeInspector(page).getByLabel('存储前的延期时间 (秒)')).toHaveValue('120');

    // 均衡箱：节拍间隔 Pitch
    const hjLabel = uniqueName('E2E-均衡');
    const hj = await addNodeAt(page, '均衡箱 OXOX', { x: 520, y: 220 }, hjLabel);
    await hj.locator('.vsm-card-v2').click();
    const pitchUnit = nodeInspector(page).getByLabel('节拍间隔 Pitch 单位');
    await pitchUnit.selectOption('min');
    const pitchMin = nodeInspector(page).getByLabel('节拍间隔 Pitch (分钟)');
    await pitchMin.fill('1');
    await pitchMin.blur();
    await pitchUnit.selectOption('sec');
    await expect(nodeInspector(page).getByLabel('节拍间隔 Pitch (秒)')).toHaveValue('60');

    // 生产工序：换型矩阵 + 多产品明细 CT
    const procLabel = uniqueName('E2E-工序二');
    const proc = await addNodeAt(page, '生产工序', { x: 420, y: 380 }, procLabel);
    await proc.locator('.vsm-card-v2').click();
    await nodeInspector(page).getByRole('tab', { name: '产能与换型' }).click();
    await nodeInspector(page)
      .locator('label.field-row', { hasText: '换型时间模式' })
      .locator('select')
      .selectOption('matrix');
    await nodeInspector(page).getByRole('button', { name: /编辑换型矩阵/ }).click();

    const matrixModal = page.locator('.modal-card', { hasText: '换型矩阵编辑器' });
    await expect(matrixModal).toBeVisible();
    const matrixUnit = matrixModal.getByLabel('换型矩阵 单位');
    await expect(matrixUnit).toHaveValue('sec');
    await matrixUnit.selectOption('min');
    await matrixModal.locator('input.matrix-cell-input').first().fill('1.5');
    await matrixModal.getByRole('button', { name: '应用换型矩阵' }).click();
    await expect(matrixModal).toBeHidden();

    // 重新打开矩阵并切回秒：单元格必须是 90（存储仍是秒）
    await nodeInspector(page).getByRole('button', { name: /编辑换型矩阵/ }).click();
    const matrixModal2 = page.locator('.modal-card', { hasText: '换型矩阵编辑器' });
    await matrixModal2.getByLabel('换型矩阵 单位').selectOption('sec');
    await expect(matrixModal2.locator('input.matrix-cell-input').first()).toHaveValue('90');
    await matrixModal2.getByRole('button', { name: '取消' }).click();

    // 多产品明细 CT
    await nodeInspector(page).getByRole('tab', { name: '多产品' }).click();
    await nodeInspector(page).getByRole('button', { name: /添加产品行/ }).click();
    const entriesUnit = nodeInspector(page).getByLabel('多产品明细 CT 单位');
    await expect(entriesUnit).toHaveValue('sec');
    await entriesUnit.selectOption('min');
    const rowCt = nodeInspector(page).locator('.prod-entry-row input[type="number"]').first();
    await rowCt.fill('1.5');
    await entriesUnit.selectOption('sec');
    await expect(rowCt).toHaveValue('90');

    // 外协订单 CT（按日需 + CT 模式）
    await nodeInspector(page).getByRole('tab', { name: '产能与换型' }).click();
    await nodeInspector(page).getByRole('button', { name: /添加占用/ }).click();
    const orderRow = nodeInspector(page).locator('.foreign-order-row').first();
    await orderRow.locator('select').selectOption('demand_ct');
    const orderUnit = nodeInspector(page).getByLabel('外部订单 CT 单位');
    await expect(orderUnit).toHaveValue('sec');
    await orderUnit.selectOption('min');
    const orderCt = orderRow.locator('label', { hasText: 'CT(' }).locator('input');
    await orderCt.fill('1.5');
    await orderUnit.selectOption('sec');
    await expect(orderCt).toHaveValue('90');

    // 清理临时项目
    const projects = await (await page.request.get('/api/projects')).json();
    const created = projects.find((p: { name: string }) => p.name === projectName);
    if (created) {
      const del = await page.request.delete(`/api/projects/${created.id}`);
      expect(del.status()).toBe(204);
    }
  });
});
