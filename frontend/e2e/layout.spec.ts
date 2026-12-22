import { expect, test } from '@playwright/test';
import {
  SEED_AS_IS_EDGES,
  SEED_AS_IS_NODES,
  addNodeAt,
  chooseToolbarMenuItem,
  createBlankProject,
  edgePath,
  edges,
  nodeTransforms,
  nodes,
  openApp,
  toast,
  toolbar,
  uniqueName,
} from './helpers';

/** 供应商 → 原材料库存：两端高度不同，四种走线形态差别明显。 */
const EDGE_ID = 'e-sup-raw';

function count(d: string, command: string): number {
  return (d.match(new RegExp(command, 'g')) ?? []).length;
}

test.describe('排版联动', () => {
  test('切换连线样式后，连线路径与工具条标题同步变化，撤销可恢复', async ({ page }) => {
    await openApp(page);

    const routingButton = toolbar(page).getByRole('button', { name: '画布连线样式' });
    await chooseToolbarMenuItem(page, '画布连线样式', '直连（经典直线）');
    await expect(routingButton).toHaveAttribute('title', '连线样式：直连');
    const straight = await edgePath(page, EDGE_ID);
    expect(count(straight, 'L')).toBe(1);
    expect(count(straight, 'C')).toBe(0);
    expect(count(straight, 'Q')).toBe(0);

    await chooseToolbarMenuItem(page, '画布连线样式', '直角折线（90° 正交）');
    await expect(routingButton).toHaveAttribute('title', '连线样式：直角折线');
    const orthogonal = await edgePath(page, EDGE_ID);
    expect(orthogonal).not.toBe(straight);
    expect(count(orthogonal, 'L')).toBeGreaterThanOrEqual(3);
    expect(count(orthogonal, 'C')).toBe(0);
    expect(count(orthogonal, 'Q')).toBe(0);

    await chooseToolbarMenuItem(page, '画布连线样式', '圆角折线（平滑拐角）');
    await expect(routingButton).toHaveAttribute('title', '连线样式：圆角折线');
    const smoothstep = await edgePath(page, EDGE_ID);
    expect(smoothstep).not.toBe(orthogonal);
    expect(count(smoothstep, 'Q')).toBeGreaterThanOrEqual(1);

    await chooseToolbarMenuItem(page, '画布连线样式', '平滑曲线（贝塞尔）');
    await expect(routingButton).toHaveAttribute('title', '连线样式：曲线');
    const bezier = await edgePath(page, EDGE_ID);
    expect(count(bezier, 'C')).toBe(1);

    // 逐级撤销回直连
    await page.keyboard.press('Control+z');
    await expect(routingButton).toHaveAttribute('title', '连线样式：圆角折线');
    await page.keyboard.press('Control+z');
    await expect(routingButton).toHaveAttribute('title', '连线样式：直角折线');
    await page.keyboard.press('Control+z');
    await expect(routingButton).toHaveAttribute('title', '连线样式：直连');
    expect(await edgePath(page, EDGE_ID)).toBe(straight);
  });

  test('自动排版（物流走向）重排节点并联动切换连线样式，撤销可恢复', async ({ page }) => {
    await openApp(page);

    const before = await nodeTransforms(page);
    await chooseToolbarMenuItem(page, '自动排版方式', '物流走向方式');

    await expect(
      toast(page, '已完成「物流走向方式」排版，连线已联动切换为直角折线'),
    ).toBeVisible();
    await expect(toolbar(page).getByRole('button', { name: '画布连线样式' })).toHaveAttribute(
      'title',
      '连线样式：直角折线',
    );
    await expect(toolbar(page).getByRole('button', { name: '自动排版方式' })).toHaveAttribute(
      'title',
      /物流走向/,
    );

    const after = await nodeTransforms(page);
    const moved = Object.keys(before).filter((id) => before[id] !== after[id]);
    expect(moved.length).toBeGreaterThanOrEqual(8);
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
    await expect(edges(page)).toHaveCount(SEED_AS_IS_EDGES);

    // 排版后节点互不重叠（允许 12px 以内的贴边误差）
    const boxes = await nodes(page).evaluateAll((els) =>
      els.map((el) => {
        const r = el.getBoundingClientRect();
        return { id: el.getAttribute('data-id') ?? '', x: r.x, y: r.y, w: r.width, h: r.height };
      }),
    );
    for (let i = 0; i < boxes.length; i += 1) {
      for (let j = i + 1; j < boxes.length; j += 1) {
        const a = boxes[i];
        const b = boxes[j];
        const overlapX = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
        const overlapY = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
        expect(overlapX > 12 && overlapY > 12, `${a.id} 与 ${b.id} 重叠`).toBe(false);
      }
    }

    await page.keyboard.press('Control+z');
    await expect(toast(page, '已撤销')).toBeVisible();
    expect(await nodeTransforms(page)).toEqual(before);
  });

  test('Shift 多选两个节点后水平对齐，中心线一致', async ({ page }) => {
    await openApp(page);
    await createBlankProject(page, uniqueName('E2E-排版'));

    const a = await addNodeAt(page, '生产工序', { x: 480, y: 250 }, 'E2E-甲');
    const b = await addNodeAt(page, '生产工序', { x: 860, y: 430 }, 'E2E-乙');

    await a.locator('.vsm-card-v2').click();
    await b.locator('.vsm-card-v2').click({ modifiers: ['Shift'] });
    await toolbar(page).getByRole('button', { name: '选中节点水平对齐' }).click();
    await expect(toast(page, '已将 2 个节点水平对齐')).toBeVisible();

    const boxA = await a.boundingBox();
    const boxB = await b.boundingBox();
    if (!boxA || !boxB) throw new Error('节点不可见');
    expect(Math.abs(boxA.y + boxA.height / 2 - (boxB.y + boxB.height / 2))).toBeLessThan(1.5);
    expect(Math.abs(boxA.x - boxB.x)).toBeGreaterThan(100); // 水平位置不变
  });

  test('视图开关：参数明细表与缩略图可切换', async ({ page }) => {
    await openApp(page);

    const paramTable = page.locator('.vsm-param-drawer');
    const minimap = page.locator('.react-flow__minimap');
    const toggle = async (name: string) => {
      // 勾选一项后菜单会关闭，所以每次单独打开
      await toolbar(page).getByRole('button', { name: '画布视图选项' }).click();
      await page.getByRole('menuitemcheckbox', { name }).click();
    };

    await expect(paramTable).toHaveCount(0);
    await expect(minimap).toBeVisible(); // 缩略图默认显示

    await toggle('参数明细表');
    expect(await paramTable.count()).toBeGreaterThan(0);
    await expect(paramTable.first()).toBeVisible();

    await toggle('显示缩略图 (MiniMap)');
    await expect(minimap).toHaveCount(0);

    await toggle('参数明细表');
    await expect(paramTable).toHaveCount(0);

    await toggle('显示缩略图 (MiniMap)');
    await expect(minimap).toBeVisible();
  });
});
