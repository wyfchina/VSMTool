import { mkdir, readFile, stat, writeFile } from 'node:fs/promises';
import { expect, test } from '@playwright/test';
import {
  SEED_AS_IS_EDGES,
  SEED_AS_IS_NODES,
  SEED_PROJECT,
  breadcrumbProject,
  chooseHeaderMenuItem,
  downloadFile,
  edges,
  nodeById,
  nodes,
  openApp,
  openProjectManager,
  projectDialog,
  saveState,
  toast,
  uniqueName,
  uploadFile,
} from './helpers';

test.describe('导入导出', () => {
  test('项目导出为 JSON 后改名单独导入，方案与图谱完整', async ({ page }, testInfo) => {
    await mkdir(testInfo.outputDir, { recursive: true });
    await openApp(page);
    await openProjectManager(page);

    const row = projectDialog(page).locator('tr.pm-row', { hasText: SEED_PROJECT }).first();
    await row.getByTitle('更多操作（复制 / 导出 / 删除）').click();
    const exported = testInfo.outputPath('seed-project.vsmproj.json');
    const download = await downloadFile(
      page,
      () => page.locator('.pm-dropdown').getByRole('button', { name: '导出' }).click(),
      exported,
    );
    expect(download.suggestedFilename()).toBe(`${SEED_PROJECT}.vsmproj.json`);

    const payload = JSON.parse(await readFile(exported, 'utf8'));
    expect(payload.project.name).toBe(SEED_PROJECT);
    expect(payload.alternatives).toHaveLength(2);
    expect(payload.alternatives[0].graph.nodes).toHaveLength(SEED_AS_IS_NODES);
    expect(payload.alternatives[0].graph.edges).toHaveLength(SEED_AS_IS_EDGES);

    // 改名单独导入，避免与示例项目同名
    const importedName = uniqueName('E2E-导入项目');
    payload.project.name = importedName;
    const renamed = testInfo.outputPath('renamed-project.vsmproj.json');
    await writeFile(renamed, JSON.stringify(payload, null, 2), 'utf8');

    await uploadFile(
      page,
      () => projectDialog(page).getByRole('button', { name: '导入项目' }).click(),
      renamed,
    );
    await expect(toast(page, `已导入项目「${importedName}」`)).toBeVisible();
    await expect(projectDialog(page)).toBeHidden();
    await expect(breadcrumbProject(page)).toHaveText(importedName);
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
    await expect(edges(page)).toHaveCount(SEED_AS_IS_EDGES);

    await openProjectManager(page);
    await expect(projectDialog(page).locator('tr.pm-row', { hasText: importedName })).toHaveCount(1);
  });

  test('方案 JSON 导出后可导回并覆盖当前画布（含未保存守卫）', async ({ page }, testInfo) => {
    await mkdir(testInfo.outputDir, { recursive: true });
    await openApp(page);

    const file = testInfo.outputPath('alternative.vsm.json');
    await downloadFile(page, () => chooseHeaderMenuItem(page, '导出方案 JSON'), file);
    const payload = JSON.parse(await readFile(file, 'utf8'));
    expect(payload.graph.nodes).toHaveLength(SEED_AS_IS_NODES);
    expect(payload.graph.edges).toHaveLength(SEED_AS_IS_EDGES);

    // 删除一个节点，制造与导出时不同的画布
    await nodeById(page, 'proc-pack').locator('.vsm-card-v2').click();
    await page.keyboard.press('Delete');
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES - 1);
    await expect(saveState(page)).toHaveText('未保存修改');

    await uploadFile(page, () => chooseHeaderMenuItem(page, '导入方案 JSON'), file);
    await page.getByRole('button', { name: '放弃修改并继续' }).click();
    await expect(toast(page, '已导入 JSON 图谱（点击保存后写入数据库）')).toBeVisible();
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
    await expect(edges(page)).toHaveCount(SEED_AS_IS_EDGES);
    await expect(saveState(page)).toHaveText('未保存修改');
  });

  test('Excel 参数表可导出并回灌，节点数量不变', async ({ page }, testInfo) => {
    await mkdir(testInfo.outputDir, { recursive: true });
    await openApp(page);

    const file = testInfo.outputPath('params.xlsx');
    const download = await downloadFile(page, () => chooseHeaderMenuItem(page, 'Excel 参数与 KPI'), file);
    expect(download.suggestedFilename()).toMatch(/\.xlsx$/);
    expect((await stat(file)).size).toBeGreaterThan(2000);

    await uploadFile(page, () => chooseHeaderMenuItem(page, '从 Excel 更新参数'), file);
    await expect(toast(page, '已从 Excel 更新工序与库存参数')).toBeVisible();
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
    await expect(edges(page)).toHaveCount(SEED_AS_IS_EDGES);
  });

  test('导入非法 JSON 时给出错误提示且画布不变', async ({ page }, testInfo) => {
    await mkdir(testInfo.outputDir, { recursive: true });
    await openApp(page);

    const broken = testInfo.outputPath('broken.json');
    await writeFile(broken, '{ not json', 'utf8');
    await uploadFile(page, () => chooseHeaderMenuItem(page, '导入方案 JSON'), broken);
    await expect(toast(page, '无法解析 JSON 文件')).toBeVisible();
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);

    const wrongShape = testInfo.outputPath('wrong-shape.json');
    await writeFile(wrongShape, JSON.stringify({ foo: 1 }), 'utf8');
    await uploadFile(page, () => chooseHeaderMenuItem(page, '导入方案 JSON'), wrongShape);
    await expect(toast(page, 'JSON 格式不正确')).toBeVisible();
    await expect(nodes(page)).toHaveCount(SEED_AS_IS_NODES);
  });
});
