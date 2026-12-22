import { expect, type Download, type Locator, type Page } from '@playwright/test';

/** 后端在空库时自动写入的示例项目（现状图 12 节点 / 16 连线，未来图 12 节点 / 14 连线）。 */
export const SEED_PROJECT = '精密机电组件制造 · 价值流改善示例';
export const SEED_AS_IS_NODES = 12;
export const SEED_AS_IS_EDGES = 16;

const runTag = Date.now().toString(36);
let counter = 0;

/** 生成一次运行内唯一的名称，避免用例之间互相干扰。 */
export function uniqueName(prefix: string): string {
  counter += 1;
  return `${prefix}-${runTag}-${counter}`;
}

export const nodes = (page: Page) => page.locator('.react-flow__node');
export const edges = (page: Page) => page.locator('.react-flow__edge');
export const toolbar = (page: Page) => page.getByRole('toolbar', { name: '画布工具条' });
export const palette = (page: Page) => page.locator('aside[aria-label="元素库"]');
export const pane = (page: Page) => page.locator('.react-flow__pane');
export const projectDialog = (page: Page) => page.getByRole('dialog', { name: '打开项目' });
export const nodeInspector = (page: Page) => page.locator('aside[aria-label="节点属性检查器"]');
export const saveState = (page: Page) => page.locator('.save-state');
export const breadcrumbProject = (page: Page) => page.locator('.crumb-proj-btn');

export const toast = (page: Page, text: string) =>
  page.locator('.rdx-toast-msg', { hasText: text });

export function nodeByLabel(page: Page, label: string): Locator {
  return nodes(page).filter({ has: page.locator('.vsm-card-title-v2', { hasText: label }) });
}

export function nodeById(page: Page, id: string): Locator {
  return page.locator(`.react-flow__node[data-id="${id}"]`);
}

/** 元素库条目：title 形如「生产工序：CT/CO/OEE/人数（点击或拖拽放置）」。 */
export function paletteItem(page: Page, label: string): Locator {
  return palette(page).locator(`button[title^="${label}："]`);
}

export async function openApp(page: Page): Promise<void> {
  await page.goto('/');
  await expect(toolbar(page)).toBeVisible();
  // 始终先打开示例项目并等图谱载入：应用若以空画布启动，首次放置节点会触发
  // React Flow 的初始「适应画布」，把画布放大到 200% 并把节点居中。
  const onSeed = (await breadcrumbProject(page).innerText()).includes(SEED_PROJECT);
  if (onSeed) {
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
  } else {
    await openProject(page, SEED_PROJECT, SEED_AS_IS_NODES);
  }
}

export async function openProjectManager(page: Page): Promise<void> {
  await page.locator('.pm-open-trigger').click();
  await expect(projectDialog(page)).toBeVisible();
}

export async function openProject(page: Page, name: string, expectedNodes?: number): Promise<void> {
  await openProjectManager(page);
  await projectDialog(page).locator('tr.pm-row', { hasText: name }).first().click();
  await expect(projectDialog(page)).toBeHidden();
  await expect(breadcrumbProject(page)).toContainText(name);
  if (expectedNodes !== undefined) {
    await expect(nodes(page)).toHaveCount(expectedNodes);
  }
}

export async function createBlankProject(page: Page, name: string): Promise<void> {
  await openProjectManager(page);
  await projectDialog(page).getByRole('button', { name: '新项目', exact: true }).click();
  const form = page.locator('form.pm-submodal');
  await form.getByLabel('项目名称').fill(name);
  await form.getByRole('button', { name: '创建并打开' }).click();
  await expect(projectDialog(page)).toBeHidden();
  await expect(breadcrumbProject(page)).toContainText(name);
  await expect(nodes(page)).toHaveCount(0);
  // 新项目沿用上一个项目的视口，这里统一重置为 100%，让节点尺寸与落点可预期
  await resetZoom(page);
}

/** 把画布缩放重置为 100%。 */
export async function resetZoom(page: Page): Promise<void> {
  const zoomButton = toolbar(page).getByTitle('点击重置缩放至 100%');
  await zoomButton.click();
  await expect(zoomButton).toHaveText('100%');
}

/** 在检查器里给当前选中节点改名。工序类节点的「名称」在「基本」分页里。 */
export async function renameSelectedNode(page: Page, label: string): Promise<void> {
  const inspector = nodeInspector(page);
  const baseTab = inspector.getByRole('tab', { name: '基本' });
  if ((await baseTab.count()) > 0) await baseTab.click();
  const input = inspector.getByLabel('名称', { exact: true });
  await input.fill(label);
  // 失焦后再按快捷键，避免按键被输入框吃掉
  await input.blur();
  await expect(nodeByLabel(page, label)).toBeVisible();
}

/** 点击元素库条目放置节点（自动选中新节点），可选在检查器里改名。 */
export async function addNode(page: Page, paletteLabel: string, newLabel?: string): Promise<Locator> {
  const before = await nodes(page).count();
  await paletteItem(page, paletteLabel).click();
  await expect(nodes(page)).toHaveCount(before + 1);
  if (newLabel) {
    await renameSelectedNode(page, newLabel);
    return nodeByLabel(page, newLabel);
  }
  return nodes(page).nth(before);
}

/** 触发一次下载并保存到指定路径。 */
export async function downloadFile(
  page: Page,
  trigger: () => Promise<void>,
  targetPath: string,
): Promise<Download> {
  const [download] = await Promise.all([page.waitForEvent('download'), trigger()]);
  await download.saveAs(targetPath);
  return download;
}

/** 触发文件选择框并上传指定文件。 */
export async function uploadFile(
  page: Page,
  trigger: () => Promise<void>,
  filePath: string,
): Promise<void> {
  const [chooser] = await Promise.all([page.waitForEvent('filechooser'), trigger()]);
  await chooser.setFiles(filePath);
}

/** 从元素库拖拽条目到画布指定位置（相对画布左上角）。 */
export async function dragPaletteItemToCanvas(
  page: Page,
  paletteLabel: string,
  offset: { x: number; y: number },
): Promise<void> {
  const before = await nodes(page).count();
  await paletteItem(page, paletteLabel).dragTo(pane(page), { targetPosition: offset });
  await expect(nodes(page)).toHaveCount(before + 1);
}

/** 拖拽放置节点到指定位置（节点中心对准落点），可选在检查器里改名。 */
export async function addNodeAt(
  page: Page,
  paletteLabel: string,
  offset: { x: number; y: number },
  newLabel?: string,
): Promise<Locator> {
  const before = await nodes(page).count();
  await paletteItem(page, paletteLabel).dragTo(pane(page), { targetPosition: offset });
  await expect(nodes(page)).toHaveCount(before + 1);
  if (newLabel) {
    await renameSelectedNode(page, newLabel);
    return nodeByLabel(page, newLabel);
  }
  return nodes(page).nth(before);
}

async function centerOf(locator: Locator): Promise<{ x: number; y: number }> {
  const box = await locator.boundingBox();
  if (!box) throw new Error('目标元素不可见，无法拖拽');
  return { x: box.x + box.width / 2, y: box.y + box.height / 2 };
}

/** 鼠标拖拽（分步移动，适配 React Flow 的指针事件）。 */
export async function dragMouse(page: Page, source: Locator, target: Locator | { x: number; y: number }): Promise<void> {
  const from = await centerOf(source);
  const to = 'boundingBox' in target ? await centerOf(target as Locator) : (target as { x: number; y: number });
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move((from.x + to.x) / 2, (from.y + to.y) / 2, { steps: 6 });
  await page.mouse.move(to.x, to.y, { steps: 6 });
  await page.mouse.up();
}

/** 从源节点右侧连接点拖到目标节点左侧连接点，建立一条连线。 */
export async function connect(page: Page, source: Locator, target: Locator): Promise<void> {
  const before = await edges(page).count();
  await dragMouse(
    page,
    source.locator('.react-flow__handle[data-handleid="right"]'),
    target.locator('.react-flow__handle[data-handleid="left"]'),
  );
  await expect(edges(page)).toHaveCount(before + 1);
}

/** 节点在画布中的位置（React Flow 写入的 transform），用于排版断言。 */
export async function nodeTransforms(page: Page): Promise<Record<string, string>> {
  return page.$$eval('.react-flow__node', (els) =>
    Object.fromEntries(
      els.map((el) => [el.getAttribute('data-id') ?? '', (el as HTMLElement).style.transform]),
    ),
  );
}

export async function edgePath(page: Page, edgeId: string): Promise<string> {
  return (
    (await page.locator(`.react-flow__edge[data-id="${edgeId}"] path.react-flow__edge-path`).getAttribute('d')) ?? ''
  );
}

/** 打开工具条上的下拉菜单并选择一项。 */
export async function chooseToolbarMenuItem(page: Page, triggerLabel: string, itemText: string): Promise<void> {
  await toolbar(page).getByRole('button', { name: triggerLabel }).click();
  await page.getByRole('menuitem', { name: itemText }).click();
}

/** 打开顶栏「导入 / 导出」菜单并选择一项。 */
export async function chooseHeaderMenuItem(page: Page, itemText: string): Promise<void> {
  await page.getByRole('button', { name: '导入 / 导出' }).click();
  await page.getByRole('menuitem', { name: itemText }).click();
}

export async function save(page: Page): Promise<void> {
  await page.locator('.top-header').getByRole('button', { name: '保存', exact: true }).click();
  await expect(saveState(page)).toHaveText('已保存');
}
