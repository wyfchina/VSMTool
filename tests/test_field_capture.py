"""VSMTool 现场采集（离线 PWA 数据包）、节点证据挂载、待核实清单与补录表闭环测试。"""

from __future__ import annotations

import base64
import json
import os
import zipfile
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from backend.app import create_app
from backend.config import get_evidence_root


@pytest.fixture()
def client(tmp_path: Path):
    db_file = tmp_path / "test_field_capture.db"
    os.environ["VSMTOOL_DB_PATH"] = str(db_file)
    app = create_app()
    with TestClient(app) as tc:
        yield tc
    os.environ.pop("VSMTOOL_DB_PATH", None)


def _make_sample_capture_dict() -> dict:
    return {
        "version": "1.0",
        "id": "fs_test_01",
        "title": "二号总装车间调研",
        "factoryName": "华东二厂",
        "productFamily": "减速箱壳体",
        "confidentialMode": False,
        "branches": ["主线", "外购支线"],
        "globalNotes": "白班走线采集",
        "cards": [
            {
                "id": "c_proc_1",
                "kind": "process",
                "name": "机加工",
                "branch": "主线",
                "flowToNext": "push",
                "ctSamplesSec": [28.4, 30.0, 31.6],
                "operators": 2,
                "machines": 2,
                "notes": "换刀偶发卡顿",
                "attachments": [
                    {
                        "id": "att_photo_1",
                        "kind": "photo",
                        "name": "cnc_station.png",
                        "mimeType": "image/png",
                        "sizeBytes": 12,
                        "zipPath": "media/att_photo_1.png",
                    },
                    {
                        "id": "att_audio_1",
                        "kind": "audio",
                        "name": "cnc_memo.webm",
                        "mimeType": "audio/webm",
                        "sizeBytes": 10,
                        "durationSec": 6.5,
                        "zipPath": "media/att_audio_1.webm",
                    },
                ],
            },
            {
                "id": "c_inv_1",
                "kind": "inventory",
                "name": "机加后缓存",
                "branch": "主线",
                "flowToNext": "unknown",
                "wipQuantity": 180,
                "wipFormulaNote": "6 托 × 30 件",
                "notes": "",
                "attachments": [],
            },
            {
                "id": "c_proc_2",
                "kind": "process",
                "name": "合流总装",
                "branch": "主线",
                "flowToNext": "pull",
                "ctSamplesSec": [],
                "operators": 3,
                "machines": 1,
                "notes": "未带秒表补测",
                "attachments": [],
            },
            {
                "id": "c_sm_1",
                "kind": "supermarket",
                "name": "成品超市",
                "branch": "主线",
                "flowToNext": "pull",
                "wipQuantity": 120,
                "notes": "",
                "attachments": [],
            },
            {
                "id": "c_obs_1",
                "kind": "observation",
                "name": "物料箱混放",
                "branch": "主线",
                "severity": "高",
                "notes": "缺少先进先出标识",
                "attachments": [],
            },
            {
                "id": "c_sub_1",
                "kind": "process",
                "name": "子件预装",
                "branch": "外购支线",
                "mergeIntoCardId": "c_proc_2",
                "flowToNext": "push",
                "ctSamplesSec": [15.0, 17.0],
                "operators": 1,
                "machines": 1,
                "notes": "",
                "attachments": [],
            },
        ],
    }


def _build_zip_bytes(
    payload: dict,
    photo_bytes: bytes = b"\x89PNG\r\n\x1a\nFAKE",
    audio_bytes: bytes = b"WEBM_FAKE_",
) -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as zf:
        zf.writestr("capture.json", json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        zf.writestr("media/att_photo_1.png", photo_bytes)
        zf.writestr("media/att_audio_1.webm", audio_bytes)
    return buf.getvalue()


def test_import_vsmfield_zip_builds_skeleton_and_evidence(client: TestClient):
    photo_bytes = b"\x89PNG\r\n\x1a\nTESTPNGDATA"
    audio_bytes = b"OggS_TEST_AUDIO_BYTES"
    payload = _make_sample_capture_dict()
    zip_bytes = _build_zip_bytes(payload, photo_bytes=photo_bytes, audio_bytes=audio_bytes)

    resp = client.post(
        "/api/field-capture/import",
        files={"file": ("survey.vsmfield.zip", zip_bytes, "application/zip")},
    )
    assert resp.status_code == 201, resp.text
    data = resp.json()

    assert data["imported_cards"] == 6
    assert data["imported_photos"] == 1
    assert data["imported_audios"] == 1

    alt = data["alternative"]
    alt_id = alt["id"]
    nodes_by_label = {n["data"]["label"]: n for n in alt["graph"]["nodes"]}

    # 秒表工序：均值 (28.4 + 30.0 + 31.6) / 3 = 30.0
    proc1 = nodes_by_label["机加工"]
    assert proc1["type"] == "process"
    assert proc1["data"]["cycleTimeSec"] == pytest.approx(30.0)
    assert proc1["data"]["dataSource"] == "stopwatch"
    assert proc1["data"]["fieldCtSamplesSec"] == [28.4, 30.0, 31.6]

    # 被支线 mergeIntoCardId 指向的工序自动升级为 assembly_process，且无样本时标 estimate
    proc2 = nodes_by_label["合流总装"]
    assert proc2["type"] == "assembly_process"
    assert proc2["data"]["cycleTimeSec"] == 0.0
    assert proc2["data"]["dataSource"] == "estimate"

    # Kaizen 观察卡生成成功
    assert "物料箱混放" in nodes_by_label
    assert nodes_by_label["物料箱混放"]["type"] == "kaizen"

    # 未知流向连线生成「待核实流向」标注
    edge_labels = [e["data"].get("label", "") for e in alt["graph"]["edges"]]
    assert "待核实流向" in edge_labels

    # 验证挂载证据检索与二进制下载一致
    ev_resp = client.get(f"/api/alternatives/{alt_id}/evidence")
    assert ev_resp.status_code == 200
    evidences = ev_resp.json()
    assert len(evidences) == 2

    photo_ev = next(e for e in evidences if e["kind"] == "photo")
    audio_ev = next(e for e in evidences if e["kind"] == "audio")
    assert photo_ev["node_id"] == proc1["id"]
    assert audio_ev["node_id"] == proc1["id"]

    dl_photo = client.get(photo_ev["url"])
    assert dl_photo.status_code == 200
    assert dl_photo.content == photo_bytes

    dl_audio = client.get(audio_ev["url"])
    assert dl_audio.status_code == 200
    assert dl_audio.content == audio_bytes


def test_import_into_existing_project_preserves_main_baseline_and_supports_json(client: TestClient):
    projects = client.get("/api/projects").json()
    existing_proj = projects[0]
    main_alt = next(a for a in existing_proj["alternatives"] if a["is_main"])

    photo_bytes = b"\x89PNG_JSON_B64"
    payload = _make_sample_capture_dict()
    payload["cards"] = [
        {
            "id": "c_only",
            "kind": "process",
            "name": "单卡工序",
            "branch": "主线",
            "flowToNext": "push",
            "ctSamplesSec": [12.0],
            "attachments": [
                {
                    "id": "att_b64",
                    "kind": "photo",
                    "name": "single.png",
                    "mimeType": "image/png",
                    "dataBase64": base64.b64encode(photo_bytes).decode("ascii"),
                }
            ],
        }
    ]

    resp = client.post(
        f"/api/field-capture/import?project_id={existing_proj['id']}",
        files={
            "file": (
                "capture.vsmfield.json",
                json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                "application/json",
            )
        },
    )
    assert resp.status_code == 201
    imported = resp.json()
    assert imported["project_id"] == existing_proj["id"]
    assert imported["alternative"]["is_main"] is False
    assert imported["imported_photos"] == 1

    # 确认原主基线未被动摇
    refreshed_proj = client.get(f"/api/projects/{existing_proj['id']}").json()
    still_main = next(a for a in refreshed_proj["alternatives"] if a["is_main"])
    assert still_main["id"] == main_alt["id"]


def test_rejects_malicious_zip_paths_and_missing_capture_json(client: TestClient):
    # 1. 路径穿越 zip
    bad_zip = BytesIO()
    with zipfile.ZipFile(bad_zip, "w") as zf:
        zf.writestr("../escape.txt", b"bad")
        zf.writestr("capture.json", b"{}")
    resp1 = client.post(
        "/api/field-capture/import",
        files={"file": ("evil.zip", bad_zip.getvalue(), "application/zip")},
    )
    assert resp1.status_code == 400
    assert "不安全" in resp1.json()["detail"]

    # 2. 缺少 capture.json
    no_json_zip = BytesIO()
    with zipfile.ZipFile(no_json_zip, "w") as zf:
        zf.writestr("media/a.png", b"123")
    resp2 = client.post(
        "/api/field-capture/import",
        files={"file": ("missing.zip", no_json_zip.getvalue(), "application/zip")},
    )
    assert resp2.status_code == 400


def test_verification_checklist_excel_roundtrip_reduces_pending_items(client: TestClient):
    zip_bytes = _build_zip_bytes(_make_sample_capture_dict())
    imported = client.post(
        "/api/field-capture/import",
        files={"file": ("survey.vsmfield.zip", zip_bytes, "application/zip")},
    ).json()
    alt_id = imported["alternative"]["id"]

    chk_before = client.get(f"/api/alternatives/{alt_id}/verification-checklist").json()
    assert chk_before["is_field_draft"] is True
    assert chk_before["missing_count"] >= 2  # 合流总装 CT 缺失 + 超市安全库存/看板缺失
    assert chk_before["high_priority_count"] >= 2

    # 下载工厂待核实补录表.xlsx
    xlsx_resp = client.get(f"/api/alternatives/{alt_id}/verification-checklist/xlsx")
    assert xlsx_resp.status_code == 200
    wb = load_workbook(BytesIO(xlsx_resp.content))
    assert wb.sheetnames == ["待核实清单", "工序参数", "库存与超市"]

    # 模拟工厂工程师填回所有工序与超市参数
    ws_proc = wb["工序参数"]
    for row_idx in range(2, ws_proc.max_row + 1):
        ws_proc.cell(row=row_idx, column=3, value=42.0)  # CT
        ws_proc.cell(row=row_idx, column=4, value=600.0)  # CO
        ws_proc.cell(row=row_idx, column=5, value=100.0)  # batchSize
        ws_proc.cell(row=row_idx, column=8, value=94.0)  # uptimePct
        ws_proc.cell(row=row_idx, column=9, value=98.5)  # yieldPct
        ws_proc.cell(row=row_idx, column=17, value="system_export")
        ws_proc.cell(row=row_idx, column=18, value="MES 30天台账回填")

    ws_inv = wb["库存与超市"]
    for row_idx in range(2, ws_inv.max_row + 1):
        ws_inv.cell(row=row_idx, column=4, value=150.0)  # quantity
        ws_inv.cell(row=row_idx, column=6, value=60.0)  # safetyStock
        ws_inv.cell(row=row_idx, column=7, value=5)  # kanbanCards

    filled_buf = BytesIO()
    wb.save(filled_buf)

    import_resp = client.post(
        f"/api/alternatives/{alt_id}/import/excel",
        files={
            "file": (
                "filled.xlsx",
                filled_buf.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )
    assert import_resp.status_code == 200, import_resp.text

    chk_after = client.get(f"/api/alternatives/{alt_id}/verification-checklist").json()
    assert chk_after["missing_count"] == 0
    assert chk_after["total_items"] < chk_before["total_items"]


def test_clone_and_delete_alternative_manages_evidence_files(client: TestClient):
    zip_bytes = _build_zip_bytes(_make_sample_capture_dict())
    imported = client.post(
        "/api/field-capture/import",
        files={"file": ("survey.vsmfield.zip", zip_bytes, "application/zip")},
    ).json()
    src_alt_id = imported["alternative"]["id"]
    ev_root = get_evidence_root()
    assert (ev_root / src_alt_id).is_dir()

    cloned = client.post(
        f"/api/alternatives/{src_alt_id}/clone",
        json={"name": "现场草图 - 改善版"},
    ).json()
    cloned_id = cloned["id"]
    cloned_evs = client.get(f"/api/alternatives/{cloned_id}/evidence").json()
    assert len(cloned_evs) == 2
    assert (ev_root / cloned_id).is_dir()

    # 单删一条证据
    del_ev = client.delete(f"/api/evidence/{cloned_evs[0]['id']}")
    assert del_ev.status_code == 204
    assert len(client.get(f"/api/alternatives/{cloned_id}/evidence").json()) == 1

    # 删除派生方案应清理派生目录但不影响源方案证据
    del_alt = client.delete(f"/api/alternatives/{cloned_id}")
    assert del_alt.status_code == 204
    assert not (ev_root / cloned_id).exists()
    assert len(client.get(f"/api/alternatives/{src_alt_id}/evidence").json()) == 2
