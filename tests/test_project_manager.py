"""项目文件管理接口回归测试（编辑、深拷贝复制、整项目导出/导入与删除）。"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_project_manager.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def test_project_file_management_lifecycle(client: TestClient):
    # 1. 创建示例项目（含 3 个方案、多产品、多班次与 VSM 4.0 数据）
    tpl = client.post("/api/projects/template/simvsm-example")
    assert tpl.status_code == 201
    orig = tpl.json()
    orig_id = orig["id"]
    orig_cals = {c["id"]: c["name"] for c in orig["shift_calendars"]}
    assert len(orig["alternatives"]) == 3
    assert len(orig["products"]) >= 2

    # 2. 编辑项目名称与描述
    upd = client.put(
        f"/api/projects/{orig_id}",
        json={"name": "示例项目-已重命名", "description": "已编辑的项目描述"},
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "示例项目-已重命名"
    assert upd.json()["description"] == "已编辑的项目描述"

    # 3. 复制整项目（验证方案数、产品数、班次日历 ID 重映射与 VSM 4.0 模型拷贝）
    dup = client.post(f"/api/projects/{orig_id}/duplicate", json={"name": "示例项目-副本"})
    assert dup.status_code == 201
    dup_proj = dup.json()
    dup_id = dup_proj["id"]
    assert dup_id != orig_id
    assert dup_proj["name"] == "示例项目-副本"
    assert dup_proj["description"] == "已编辑的项目描述"
    assert len(dup_proj["alternatives"]) == len(orig["alternatives"])
    assert len(dup_proj["products"]) == len(orig["products"])
    assert len(dup_proj["shift_calendars"]) == len(orig["shift_calendars"])

    dup_cal_ids = {c["id"] for c in dup_proj["shift_calendars"]}
    assert dup_cal_ids.isdisjoint(set(orig_cals.keys()))

    # 校验方案内工序节点引用的班次日历已映射到副本新日历 ID
    dup_alt0_detail = client.get(f"/api/alternatives/{dup_proj['alternatives'][0]['id']}").json()
    for node in dup_alt0_detail["graph"]["nodes"]:
        cal_ref = node.get("data", {}).get("shiftCalendarId")
        if cal_ref:
            assert cal_ref in dup_cal_ids

    # 4. 整项目导出 .vsmproj.json 并重新导入为独立新项目
    exp = client.get(f"/api/projects/{orig_id}/export")
    assert exp.status_code == 200
    bundle = exp.json()
    assert bundle["format"] == "vsmtool-project"
    assert len(bundle["alternatives"]) == 3

    imp = client.post("/api/projects/import", json=bundle)
    assert imp.status_code == 201
    imp_proj = imp.json()
    assert imp_proj["id"] not in {orig_id, dup_id}
    assert len(imp_proj["alternatives"]) == 3
    assert len(imp_proj["products"]) == len(orig["products"])

    # 5. 兼容单方案 JSON 导入
    single_imp = client.post(
        "/api/projects/import",
        json={
            "name": "单方案导入项目",
            "customer_demand_per_day": 500,
            "available_time_sec_per_day": 28800,
            "graph": dup_alt0_detail["graph"],
        },
    )
    assert single_imp.status_code == 201
    assert single_imp.json()["name"] == "单方案导入项目"
    assert len(single_imp.json()["alternatives"]) == 1

    # 6. 删除项目
    del_resp = client.delete(f"/api/projects/{dup_id}")
    assert del_resp.status_code == 204
    assert client.get(f"/api/projects/{dup_id}").status_code == 404
