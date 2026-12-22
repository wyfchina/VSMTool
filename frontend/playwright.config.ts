import { defineConfig, devices } from '@playwright/test';
import { existsSync, readFileSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const CONFIG_DIR = dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = resolve(CONFIG_DIR, '..');
const E2E_DIR = resolve(CONFIG_DIR, 'e2e');

/** E2E 专用后端端口（高位端口，避免与本机其他服务冲突；可用环境变量覆盖）。 */
const PORT = Number(process.env.VSMTOOL_E2E_PORT ?? 18092);
const BASE_URL = `http://127.0.0.1:${PORT}`;

/** E2E 专用数据库（npm 脚本会在启动前清空 e2e/.tmp）。 */
const DB_PATH = resolve(E2E_DIR, '.tmp', 'vsmtool-e2e.db');

/**
 * 解析用于启动后端的 Python 解释器：
 * 1. 环境变量 VSMTOOL_PYTHON；
 * 2. Windows 下复用 vsmtool.bat 里写死的解释器（与用户日常启动一致）；
 * 3. 仓库内的 .venv；
 * 4. PATH 中的 python。
 */
function resolvePython(): string {
  if (process.env.VSMTOOL_PYTHON) return process.env.VSMTOOL_PYTHON;

  if (process.platform === 'win32') {
    const launcher = resolve(REPO_ROOT, 'vsmtool.bat');
    if (existsSync(launcher)) {
      const first = readFileSync(launcher, 'utf8').trim().split(/\s+/)[0];
      if (first && existsSync(first)) return first;
    }
  }

  const venv = resolve(
    REPO_ROOT,
    process.platform === 'win32' ? '.venv/Scripts/python.exe' : '.venv/bin/python',
  );
  if (existsSync(venv)) return venv;

  return 'python';
}

const edgeChannel = process.env.PLAYWRIGHT_CHANNEL ?? (process.platform === 'win32' ? 'msedge' : undefined);

// Playwright 在 Windows 上用 `taskkill /T /F` 结束 webServer 进程树。个别环境（例如精简 PATH 的沙箱）
// 的 PATH 里只有未展开的 `%SystemRoot%\system32`，cmd 找不到 taskkill，测试跑完后会卡在收尾。
// 这里确保 System32 的绝对路径在 PATH 中；正常机器上该目录已在 PATH 里，不会产生任何影响。
if (process.platform === 'win32') {
  const system32 = resolve(process.env.SystemRoot ?? 'C:\\Windows', 'System32');
  const entries = (process.env.PATH ?? '').split(';').map((entry) => entry.trim().toLowerCase());
  if (!entries.includes(system32.toLowerCase())) {
    process.env.PATH = `${system32};${process.env.PATH ?? ''}`;
  }
}

export default defineConfig({
  testDir: E2E_DIR,
  testMatch: '**/*.spec.ts',
  outputDir: resolve(E2E_DIR, '.results'),
  globalSetup: resolve(E2E_DIR, 'global-setup.ts'),

  // 同一套后端与数据库，用例串行执行，避免互相改到对方的项目数据。
  fullyParallel: false,
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: 90_000,
  expect: { timeout: 10_000 },
  reporter: [['list']],

  use: {
    baseURL: BASE_URL,
    viewport: { width: 1680, height: 950 },
    locale: 'zh-CN',
    timezoneId: 'Asia/Shanghai',
    actionTimeout: 15_000,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
  },

  projects: [
    {
      name: 'edge',
      use: {
        ...devices['Desktop Edge'],
        channel: edgeChannel,
        viewport: { width: 1680, height: 950 },
      },
    },
  ],

  // 后端直接托管 frontend/dist（生产构建），单进程即可同时提供 API 与页面。
  webServer: {
    command: `"${resolvePython()}" run_server.py --host 127.0.0.1 --port ${PORT}`,
    cwd: REPO_ROOT,
    url: `${BASE_URL}/api/projects`,
    reuseExistingServer: false,
    timeout: 60_000,
    // 默认不把 uvicorn 访问日志打进测试输出；排查后端问题时设 PW_WEBSERVER_LOGS=1
    stdout: process.env.PW_WEBSERVER_LOGS ? 'pipe' : 'ignore',
    stderr: process.env.PW_WEBSERVER_LOGS ? 'pipe' : 'ignore',
    env: { VSMTOOL_DB_PATH: DB_PATH },
  },
});
