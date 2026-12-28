"""SPA 兜底路由路径穿越拦截的跨平台一致性回归（云端迁移发现的平台差异）。

背景：`backend/app.py` 的 SPA 兜底原先只靠 `resolve()` + `is_relative_to(root)` 拦截越界。
Windows 把反斜杠当路径分隔符，`/..%5c..%5cpyproject.toml` 会越界并返回 404；POSIX 不把反斜杠
当分隔符，同一请求落到兜底返回 `index.html`（200，无文件泄露但口径不一致）。整改后按最严口径
统一返回 404。

本文件只新增断言，不修改 `tests/test_batch1_fixes.py` 的既有断言。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.config import FRONTEND_DIST_DIR

_TRAVERSAL_PATHS = [
    "/..%2f..%2fpyproject.toml",
    "/%2e%2e/%2e%2e/pyproject.toml",
    "/..%5c..%5cpyproject.toml",
    "/..%5c..%2fpyproject.toml",
    "/sub/..%2f..%2fpyproject.toml",
    "/assets/..%5c..%5c..%5cpyproject.toml",
]


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_spa_traversal.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_spa_traversal_paths_return_404_on_every_platform(client: TestClient):
    if not FRONTEND_DIST_DIR.exists():
        pytest.skip("frontend/dist 不存在，SPA 兜底路由未注册")

    for path in _TRAVERSAL_PATHS:
        resp = client.get(path)
        assert resp.status_code == 404, f"{path} -> {resp.status_code}"
        assert "fastapi" not in resp.text


def test_spa_fallback_still_serves_index_for_normal_routes(client: TestClient):
    if not FRONTEND_DIST_DIR.exists():
        pytest.skip("frontend/dist 不存在，SPA 兜底路由未注册")

    for path in ("/", "/flow-diagnostics", "/some/spa/route"):
        resp = client.get(path)
        assert resp.status_code == 200, f"{path} -> {resp.status_code}"
        assert "<html" in resp.text.lower()
