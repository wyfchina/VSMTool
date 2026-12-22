// 清空 E2E 专用临时目录（数据库、证据附件），保证每次运行从干净状态开始。
// 必须在后端启动前执行，因此由 npm 脚本调用，而不是放在 Playwright 的 globalSetup 里。
import { mkdirSync, rmSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const tmpDir = resolve(dirname(fileURLToPath(import.meta.url)), '.tmp');
rmSync(tmpDir, { recursive: true, force: true });
mkdirSync(tmpDir, { recursive: true });
