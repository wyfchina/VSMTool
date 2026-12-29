"""BL-006 Phase 2（VSM-CDM-01）：VSMTool 边界适配层 R1–R6 准入门禁测试。"""

from __future__ import annotations

import ast
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
import threading
from typing import Any

import pytest

from integrations.cdm_uns import (
    VsmCdmExportError,
    export_project_from_sqlite,
    export_vsm_snapshot_to_bundle,
    pull_fdl_calibration_preview,
)
from sc_cdm_core import (
    CdmUnsReadonlyClient,
    run_app_integration_gates,
    verify_anchor_bundle_local,
)

ROOT_DIR = Path(__file__).resolve().parents[1]
REAL_VSM_DB = Path(r"C:\AI\VSMTool\output\vsmtool.db")


def _sample_snapshot(*, estimate_node: bool = False) -> dict[str, Any]:
    return {
        "project": {
            "id": "proj-vsm-001",
            "name": "示例阀体产线",
            "customer_demand_per_day": 500.0,
            "updated_at": "2026-12-20 08:00:00",
        },
        "alternative": {
            "id": "alt-vsm-001",
            "name": "基准线",
            "customer_demand_per_day": 500.0,
            "updated_at": "2026-12-20 08:00:00",
        },
        "products": [
            {
                "id": "prod-001",
                "name": "阀体总成",
                "sku_code": "VALVE-DEMO",
                "daily_demand": 500.0,
                "mix_ratio": 1.0,
            }
        ],
        "shiftCalendars": [
            {
                "id": "cal-001",
                "name": "双班制",
                "shifts_json": json.dumps(
                    {
                        "workdays_per_week": 6,
                        "shifts": [
                            {"start_hour": 8.0, "end_hour": 16.0, "pause_minutes": 30},
                            {"start_hour": 16.0, "end_hour": 24.0, "pause_minutes": 30},
                        ],
                    }
                ),
            }
        ],
        "graph": {
            "nodes": [
                {
                    "id": "sup-a",
                    "type": "supplier",
                    "position": {"x": 0, "y": 100},
                    "data": {"label": "铸件供应商", "dataSource": "system_export"},
                },
                {
                    "id": "proc-p1",
                    "type": "process",
                    "position": {"x": 200, "y": 100},
                    "data": {
                        "label": "粗加工",
                        "productName": "阀体壳体",
                        "cycleTimeSec": 45.0,
                        "changeoverTimeSec": 600.0,
                        "yieldPct": 98.0,
                        "dataSource": "estimate" if estimate_node else "stopwatch",
                    },
                },
                {
                    "id": "proc-p2",
                    "type": "process",
                    "position": {"x": 200, "y": 260},
                    "data": {
                        "label": "阀芯精磨",
                        "productName": "阀芯",
                        "cycleTimeSec": 30.0,
                        "changeoverTimeSec": 300.0,
                        "yieldPct": 99.0,
                        "dataSource": "system_export",
                    },
                },
                {
                    "id": "proc-p3",
                    "type": "assembly_process",
                    "position": {"x": 450, "y": 180},
                    "data": {
                        "label": "总成合流装配",
                        "productName": "阀体总成",
                        "cycleTimeSec": 60.0,
                        "changeoverTimeSec": 450.0,
                        "yieldPct": 99.5,
                        "dataSource": "system_export",
                    },
                },
                {
                    "id": "cust-main",
                    "type": "customer",
                    "position": {"x": 700, "y": 180},
                    "data": {"label": "总装厂客户", "dataSource": "system_export"},
                },
            ],
            "edges": [
                {
                    "id": "e1",
                    "source": "sup-a",
                    "target": "proc-p1",
                    "data": {"flowKind": "transport", "transitDays": 2},
                },
                {
                    "id": "e2",
                    "source": "proc-p1",
                    "target": "proc-p3",
                    "data": {"flowKind": "push", "bomMultiplier": 2.0},
                },
                {
                    "id": "e3",
                    "source": "proc-p2",
                    "target": "proc-p3",
                    "data": {"flowKind": "push", "bomMultiplier": 1.0},
                },
                {
                    "id": "e4",
                    "source": "proc-p3",
                    "target": "cust-main",
                    "data": {"flowKind": "transport"},
                },
            ],
        },
        "informationFlowModel": None,
        "fieldEvidences": [],
    }


def _seed_sqlite(db_path: Path, snapshot: dict[str, Any]) -> None:
    con = sqlite3.connect(db_path)
    con.executescript(
        """
        CREATE TABLE projects (id TEXT PRIMARY KEY, name TEXT, customer_demand_per_day REAL, updated_at TEXT);
        CREATE TABLE alternatives (id TEXT PRIMARY KEY, project_id TEXT, name TEXT, is_main INTEGER, sort_index INTEGER, customer_demand_per_day REAL, graph_json TEXT, updated_at TEXT);
        CREATE TABLE products (id TEXT PRIMARY KEY, project_id TEXT, name TEXT, sku_code TEXT, daily_demand REAL, mix_ratio REAL);
        CREATE TABLE shift_calendars (id TEXT PRIMARY KEY, project_id TEXT, name TEXT, shifts_json TEXT);
        CREATE TABLE information_flow_models (alternative_id TEXT PRIMARY KEY, model_json TEXT);
        CREATE TABLE field_evidences (id TEXT PRIMARY KEY, alternative_id TEXT, node_id TEXT, note TEXT);
        """
    )
    p = snapshot["project"]
    a = snapshot["alternative"]
    con.execute(
        "INSERT INTO projects VALUES (?,?,?,?)",
        (p["id"], p["name"], p["customer_demand_per_day"], p["updated_at"]),
    )
    con.execute(
        "INSERT INTO alternatives VALUES (?,?,?,?,?,?,?,?)",
        (
            a["id"],
            p["id"],
            a["name"],
            1,
            0,
            a["customer_demand_per_day"],
            json.dumps(snapshot["graph"], ensure_ascii=False),
            a["updated_at"],
        ),
    )
    for prod in snapshot["products"]:
        con.execute(
            "INSERT INTO products VALUES (?,?,?,?,?,?)",
            (prod["id"], p["id"], prod["name"], prod["sku_code"], prod["daily_demand"], prod["mix_ratio"]),
        )
    for cal in snapshot["shiftCalendars"]:
        con.execute(
            "INSERT INTO shift_calendars VALUES (?,?,?,?)",
            (cal["id"], p["id"], cal["name"], cal["shifts_json"]),
        )
    con.commit()
    con.close()


def test_g1_ast_isolation_and_readonly_sqlite(tmp_path: Path) -> None:
    forbidden = {"core", "ledger", "control_plane", "adapters", "httpx", "requests", "fastapi"}
    violations: list[str] = []
    for py_file in (ROOT_DIR / "integrations" / "cdm_uns").glob("*.py"):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.split(".")[0] in forbidden:
                        violations.append(f"{py_file.name}: {alias.name}")
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                if node.module.split(".")[0] in forbidden:
                    violations.append(f"{py_file.name}: {node.module}")
    assert not violations, violations

    db_path = tmp_path / "vsm_readonly.db"
    _seed_sqlite(db_path, _sample_snapshot())
    before_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    bundle = export_project_from_sqlite(db_path, project_id="proj-vsm-001")
    after_sha = hashlib.sha256(db_path.read_bytes()).hexdigest()
    assert before_sha == after_sha
    assert verify_anchor_bundle_local(bundle).passed is True
    assert bundle["anchors"]["CalendarProfile"][0]["shifts"][1]["endHHMM"] == "24:00"
    assert len(bundle["anchors"]["BOPRoute"][0]["operations"]) == 3


def test_g2_to_g5_r6_gates_pass_for_vsm_canvas_and_planning_scenario() -> None:
    bundle = export_vsm_snapshot_to_bundle(_sample_snapshot())
    assert all(
        "plannedVolumePerPeriod" not in mat and "periodUnit" not in mat
        for mat in bundle["anchors"]["MaterialDefinition"]
    )

    mutated_canvas = json.loads(json.dumps(bundle["domainViews"]["vsm_canvas"]))
    mutated_canvas["records"][0]["canvas_x"] = 999.0
    res_canvas = run_app_integration_gates(
        bundle=bundle,
        mutated_view_domain="vsm_canvas",
        mutated_view_doc=mutated_canvas,
    )
    assert res_canvas["overallPassed"] is True, res_canvas

    mutated_plan = json.loads(json.dumps(bundle["domainViews"]["planning_scenario"]))
    mutated_plan["records"][0]["planning_plannedVolumePerPeriod"] = 900.0
    res_plan = run_app_integration_gates(
        bundle=bundle,
        mutated_view_domain="planning_scenario",
        mutated_view_doc=mutated_plan,
    )
    assert res_plan["overallPassed"] is True, res_plan


def test_g6_non_production_estimate_is_isolated() -> None:
    snap = _sample_snapshot(estimate_node=True)
    with pytest.raises(VsmCdmExportError) as exc_info:
        export_vsm_snapshot_to_bundle(snap, allow_non_production=False)
    assert exc_info.value.code == "E_NON_PRODUCTION_FORBIDDEN"

    bundle = export_vsm_snapshot_to_bundle(snap, allow_non_production=True)
    p1 = next(op for op in bundle["anchors"]["OperationDefinition"] if op["id"] == "op-proc-p1")
    assert p1["dataOrigin"] == "simulation"
    assert p1["authorityStatus"] == "candidate_not_approved"


def test_mode_b_fdl_calibration_preview_preserves_device_changeover(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    snap = _sample_snapshot()
    bundle = export_vsm_snapshot_to_bundle(snap)
    payload = {
        "calibrationFeedVersion": "fdl-calibration/v1",
        "dataQualitySummary": {"excludedNonProductionCount": 2},
        "buckets": [
            {
                "roleId": "role-proc-p1",
                "operationDefId": "op-proc-p1",
                "unitMode": "Production",
                "cycleTimeSec": {"sampleCount": 2, "mean": 20.0},
                "changeoverTimeSec": {"sampleCount": 1, "mean": 620.0},
                "yieldMetrics": {"passCount": 1, "failCount": 1, "evaluatedCount": 2, "firstPassYield": 0.5},
            },
            {
                "roleId": "role-proc-p1",
                "operationDefId": None,
                "unitMode": "Changeover",
                "changeoverTimeSec": {"sampleCount": 3, "mean": 900.0},
            },
            {
                "roleId": "role-proc-p1",
                "operationDefId": None,
                "unitMode": "UNKNOWN",
                "changeoverTimeSec": {"sampleCount": 0, "mean": None},
                "yieldMetrics": {"passCount": 1, "failCount": 1, "evaluatedCount": 2, "firstPassYield": 0.5},
            },
        ],
    }

    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.delenv("NO_PROXY", raising=False)
    try:
        client = CdmUnsReadonlyClient(f"http://127.0.0.1:{port}")
        preview = pull_fdl_calibration_preview(
            client,
            external_id_maps=bundle["externalIdMaps"],
            window_start="2026-12-01T00:00:00Z",
            window_end="2026-12-02T00:00:00Z",
            current_nodes=snap["graph"]["nodes"],
        )
    finally:
        server.shutdown()
        server.server_close()

    assert preview["readOnly"] is True
    assert preview["rawFeedSummary"]["calibrationVersion"] == "fdl-calibration/v1"
    assert len(preview["nodeCalibrationProposals"]) == 1
    p = preview["nodeCalibrationProposals"][0]
    assert p["vsmNodeId"] == "proc-p1"
    assert p["measured"]["cycleTimeAvgSec"] == 20.0
    assert p["measured"]["yieldRate"] == 0.5
    assert p["measured"]["yieldBasis"] == "firstPassYield"
    assert p["deltas"]["cycleTimeSec"] == -25.0
    assert p["deltas"]["yieldPct"] == -48.0
    assert len(preview["deviceLevelChangeovers"]) == 1
    assert preview["deviceLevelChangeovers"][0]["vsmNodeId"] == "proc-p1"
    assert len(preview["roleLevelUnassignedBuckets"]) == 1
    assert preview["rawFeedSummary"]["excludedNonProductionCount"] == 2


def test_real_valve_x200_readonly_export() -> None:
    if not REAL_VSM_DB.is_file():
        pytest.skip("本机不存在真实 vsmtool.db")
    before_sha = hashlib.sha256(REAL_VSM_DB.read_bytes()).hexdigest()
    bundle = export_project_from_sqlite(REAL_VSM_DB, project_name_like="VALVE-X200")
    after_sha = hashlib.sha256(REAL_VSM_DB.read_bytes()).hexdigest()
    assert before_sha == after_sha
    check = verify_anchor_bundle_local(bundle)
    assert check.passed is True, check.errors
    assert len(bundle["anchors"]["OperationDefinition"]) == 5
    assert bundle["anchors"]["CalendarProfile"][0]["shifts"][-1]["endHHMM"] == "24:00"
    assert "planning_scenario" in bundle["domainViews"]
    assert "vsm_canvas" in bundle["domainViews"]
