import { existsSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

/**
 * 运行前检查：后端托管的是 frontend/dist，没有构建产物时直接给出可执行的提示，
 * 而不是让用例以「页面空白」的形式失败。
 */
export default function globalSetup(): void {
  const e2eDir = dirname(fileURLToPath(import.meta.url));
  const distIndex = resolve(e2eDir, '..', 'dist', 'index.html');
  if (!existsSync(distIndex)) {
    throw new Error(
      '未找到 frontend/dist/index.html，请先执行 `npm run build`（或直接用 `npm run e2e`）。',
    );
  }
}
