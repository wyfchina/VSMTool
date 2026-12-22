import { expect, test } from '@playwright/test';
import {
  addNode,
  addNodeAt,
  breadcrumbProject,
  connect,
  createBlankProject,
  dragMouse,
  edges,
  nodeByLabel,
  nodeInspector,
  nodes,
  openApp,
  openProject,
  pane,
  save,
  saveState,
  toast,
  toolbar,
  uniqueName,
} from './helpers';

test.describe('画布交互', () => {
  test.beforeEach(async ({ page }) => {
    await openApp(page);
    await createBlankProject(page, uniqueName('E2E-画布'));
  });

  test('点击元素库放置节点并改名，撤销 / 重做逐步回退', async ({ page }) => {
    await addNode(page, '生产工序', 'E2E-工序甲');
    await expect(saveState(page)).toHaveText('未保存修改');

    await page.keyboard.press('Control+z'); // 撤销改名
    await expect(toast(page, '已撤销')).toBeVisible();
    await expect(nodes(page)).toHaveCount(1);
    await expect(nodeByLabel(page, 'E2E-工序甲')).toHaveCount(0);

    await page.keyboard.press('Control+z'); // 撤销放置
    await expect(nodes(page)).toHaveCount(0);

    await page.keyboard.press('Control+y'); // 重做放置
    await expect(nodes(page)).toHaveCount(1);
    await page.keyboard.press('Control+y'); // 重做改名
    await expect(nodeByLabel(page, 'E2E-工序甲')).toBeVisible();
  });

  test('从元素库拖拽节点到画布，节点出现在落点附近', async ({ page }) => {
    const paneBox = await pane(page).boundingBox();
    if (!paneBox) throw new Error('画布不可见');

    const drop = { x: 700, y: 200 }; // 空白画布中央有空状态提示卡片，落点避开它
    await addNodeAt(page, '库存/缓冲', drop);

    const box = await nodes(page).first().boundingBox();
    if (!box) throw new Error('节点不可见');
    // 落点即节点左上角
    expect(Math.abs(box.x - paneBox.x - drop.x)).toBeLessThan(15);
    expect(Math.abs(box.y - paneBox.y - drop.y)).toBeLessThan(15);
  });

  test('拖拽连接点建立连线，选中连线后按 Delete 删除', async ({ page }) => {
    const supplier = await addNodeAt(page, '供应商', { x: 450, y: 300 }, 'E2E-供应商');
    const process = await addNodeAt(page, '生产工序', { x: 820, y: 300 }, 'E2E-工序');

    await connect(page, supplier, process);
    const edge = edges(page).first();

    await edge.click();
    await expect(edge).toHaveClass(/selected/);
    await page.keyboard.press('Delete');
    await expect(edges(page)).toHaveCount(0);
    await expect(nodes(page)).toHaveCount(2);
  });

  test('拖动节点改变位置，Delete 删除选中节点，撤销可恢复', async ({ page }) => {
    const node = await addNodeAt(page, '生产工序', { x: 500, y: 250 }, 'E2E-工序');
    const card = node.locator('.vsm-card-v2');

    const before = await card.boundingBox();
    if (!before) throw new Error('节点不可见');
    await dragMouse(page, card, {
      x: before.x + before.width / 2 + 260,
      y: before.y + before.height / 2 + 60,
    });
    const after = await card.boundingBox();
    if (!after) throw new Error('节点不可见');
    expect(after.x - before.x).toBeGreaterThan(200);
    expect(after.y - before.y).toBeGreaterThan(30);

    await card.click();
    await page.keyboard.press('Delete');
    await expect(nodes(page)).toHaveCount(0);

    await page.keyboard.press('Control+z');
    await expect(nodes(page)).toHaveCount(1);
    await expect(nodeByLabel(page, 'E2E-工序')).toBeVisible();
  });

  test('修改节点参数并保存，刷新页面后修改仍在', async ({ page }) => {
    const projectName = (await breadcrumbProject(page).innerText()).trim();

    const node = await addNodeAt(page, '生产工序', { x: 500, y: 250 }, 'E2E-工序');
    await node.locator('.vsm-card-v2').click();

    await nodeInspector(page).getByRole('tab', { name: '产能与换型' }).click();
    const ct = nodeInspector(page).getByLabel('周期 CT (秒)');
    await ct.fill('45');
    await ct.blur();
    await expect(saveState(page)).toHaveText('未保存修改');

    await save(page);

    await page.reload();
    await openApp(page);
    await openProject(page, projectName, 1);
    await toolbar(page).getByRole('button', { name: '适应画布 (Shift+1)' }).click();
    await expect(nodeByLabel(page, 'E2E-工序')).toBeVisible();
    await nodeByLabel(page, 'E2E-工序').locator('.vsm-card-v2').click();
    await nodeInspector(page).getByRole('tab', { name: '产能与换型' }).click();
    await expect(nodeInspector(page).getByLabel('周期 CT (秒)')).toHaveValue('45');
  });

  test('空白项目启动后放置首个节点，画布保持 100% 且节点落在落点', async ({ page }) => {
    const projectName = (await breadcrumbProject(page).innerText()).trim();

    // 以空画布重新启动应用：修复前首个节点会被挂起的初始「适应画布」放大到 200% 并居中
    await page.reload();
    await expect(toolbar(page)).toBeVisible();
    await expect(breadcrumbProject(page)).toContainText(projectName);
    await expect(nodes(page)).toHaveCount(0);

    const paneBox = await pane(page).boundingBox();
    if (!paneBox) throw new Error('画布不可见');
    const drop = { x: 700, y: 200 }; // 空白画布中央有空状态提示卡片，落点避开它
    await addNodeAt(page, '库存/缓冲', drop);

    // 等节点测量完成，确认没有触发自动适配
    await page.waitForTimeout(600);
    await expect(toolbar(page).getByTitle('点击重置缩放至 100%')).toHaveText('100%');

    const box = await nodes(page).first().boundingBox();
    if (!box) throw new Error('节点不可见');
    expect(Math.abs(box.x - paneBox.x - drop.x)).toBeLessThan(15);
    expect(Math.abs(box.y - paneBox.y - drop.y)).toBeLessThan(15);
  });

  test('以非空项目启动时自动适配画布，所有节点都在可视区内', async ({ page }) => {
    const projectName = (await breadcrumbProject(page).innerText()).trim();

    // 以空画布重新启动后放置节点：此时视口为初始状态，落点即画布坐标
    await page.reload();
    await expect(toolbar(page)).toBeVisible();
    await expect(breadcrumbProject(page)).toContainText(projectName);
    await expect(nodes(page)).toHaveCount(0);

    const firstPane = await pane(page).boundingBox();
    if (!firstPane) throw new Error('画布不可见');
    await addNodeAt(page, '库存/缓冲', {
      x: Math.round(firstPane.width * 0.3),
      y: Math.round(firstPane.height * 0.25),
    });
    // 第二个节点贴近右缘：100% 缩放下会有一半在可视区外，必须自动适配才能全部看到
    await addNodeAt(page, '库存/缓冲', {
      x: firstPane.width - 30,
      y: Math.round(firstPane.height * 0.45),
    });
    await save(page);

    await page.reload();
    await expect(toolbar(page)).toBeVisible();
    await expect(breadcrumbProject(page)).toContainText(projectName);
    await expect(nodes(page)).toHaveCount(2);

    const paneBox = await pane(page).boundingBox();
    if (!paneBox) throw new Error('画布不可见');
    const allInside = async () => {
      const boxes = await nodes(page).evaluateAll((els) =>
        els.map((el) => {
          const r = el.getBoundingClientRect();
          return { left: r.left, top: r.top, right: r.right, bottom: r.bottom };
        }),
      );
      return (
        boxes.length === 2 &&
        boxes.every(
          (b) =>
            b.left >= paneBox.x - 1 &&
            b.top >= paneBox.y - 1 &&
            b.right <= paneBox.x + paneBox.width + 1 &&
            b.bottom <= paneBox.y + paneBox.height + 1,
        )
      );
    };
    await expect.poll(allInside, { timeout: 5000 }).toBe(true);
  });
});
