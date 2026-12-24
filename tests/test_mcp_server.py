"""VSMTool 本地 stdio MCP Server 端到端回归测试。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from backend.config import OUTPUT_DIR, ROOT_DIR

EXPECTED_TOOLS = {
    "list_projects",
    "get_alternative",
    "list_alternative_nodes",
    "get_node_detail",
    "create_vsm_project",
    "clone_alternative",
    "patch_alternative_graph",
    "calculate_vsm_kpis",
    "run_discrete_simulation",
    "query_simulation_summary",
    "diagnose_simulation_timeseries",
    "diagnose_flow_physics",
    "run_wip_sweep_experiment",
    "compare_alternatives",
    "run_resilience_analysis",
    "export_alternative_artifact",
}


class _McpSubprocessClient:
    def __init__(self, db_path: Path) -> None:
        env = os.environ.copy()
        env["VSMTOOL_DB_PATH"] = str(db_path)
        env["PYTHONPATH"] = str(ROOT_DIR)
        env["PYTHONUTF8"] = "1"
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "backend.mcp_server"],
            cwd=str(ROOT_DIR),
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        self._next_id = 1

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self.proc.stdin is not None
        payload = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        assert self.proc.stdin is not None and self.proc.stdout is not None
        req_id = self._next_id
        self._next_id += 1
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        raw_line = self.proc.stdout.readline()
        assert raw_line, f"MCP 服务提前退出，stderr={self.proc.stderr.read() if self.proc.stderr else ''}"
        resp = json.loads(raw_line)
        assert resp["id"] == req_id
        return resp

    def call_tool(self, name: str, arguments: dict[str, Any]) -> tuple[bool, Any]:
        resp = self.request("tools/call", {"name": name, "arguments": arguments})
        assert "result" in resp, f"MCP 返回错误：{resp}"
        res = resp["result"]
        text = res["content"][0]["text"]
        is_err = bool(res.get("isError"))
        if is_err:
            return True, text
        return False, json.loads(text)

    def close(self) -> int:
        if self.proc.stdin and not self.proc.stdin.closed:
            self.proc.stdin.close()
        rc = self.proc.wait(timeout=10)
        return rc


def _build_sample_graph() -> dict[str, Any]:
    return {
        "nodes": [
            {
                "id": "sup-1",
                "type": "supplier",
                "position": {"x": 0, "y": 0},
                "data": {"label": "原料供应商", "deliveryFrequencyDays": 5, "batchSize": 1000, "reliabilityPct": 95},
            },
            {
                "id": "inv-0",
                "type": "inventory",
                "position": {"x": 0, "y": 0},
                "data": {"label": "原料仓", "quantity": 600, "maxCapacity": 1200},
            },
            {
                "id": "proc-1",
                "type": "process",
                "position": {"x": 0, "y": 0},
                "data": {
                    "label": "CNC 加工",
                    "cycleTimeSec": 85,
                    "changeoverTimeSec": 1800,
                    "batchSize": 100,
                    "machines": 1,
                    "operators": 1,
                    "uptimePct": 92,
                    "yieldPct": 98,
                },
            },
            {
                "id": "inv-1",
                "type": "inventory",
                "position": {"x": 0, "y": 0},
                "data": {"label": "半成品缓存", "quantity": 400, "maxCapacity": 1000},
            },
            {
                "id": "proc-2",
                "type": "process",
                "position": {"x": 0, "y": 0},
                "data": {
                    "label": "装配包装",
                    "cycleTimeSec": 50,
                    "changeoverTimeSec": 600,
                    "batchSize": 100,
                    "machines": 1,
                    "operators": 1,
                    "uptimePct": 96,
                    "yieldPct": 99,
                    "dataSource": "stopwatch",
                },
            },
            {
                "id": "cust-1",
                "type": "customer",
                "position": {"x": 0, "y": 0},
                "data": {"label": "总装客户", "dailyDemand": 300},
            },
        ],
        "edges": [
            {"id": "e1", "source": "sup-1", "target": "inv-0", "data": {"flowKind": "transport"}},
            {"id": "e2", "source": "inv-0", "target": "proc-1", "data": {"flowKind": "push"}},
            {"id": "e3", "source": "proc-1", "target": "inv-1", "data": {"flowKind": "push"}},
            {"id": "e4", "source": "inv-1", "target": "proc-2", "data": {"flowKind": "push"}},
            {"id": "e5", "source": "proc-2", "target": "cust-1", "data": {"flowKind": "push"}},
        ],
    }


def test_mcp_server_end_to_end(tmp_path: Path) -> None:
    db_path = tmp_path / "mcp_e2e.db"
    client = _McpSubprocessClient(db_path)
    exported_files: list[Path] = []
    try:
        init_resp = client.request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}})
        assert init_resp["result"]["serverInfo"]["name"] == "vsmtool"

        client.notify("notifications/initialized")
        ping_resp = client.request("ping")
        assert ping_resp["result"] == {}

        tools_resp = client.request("tools/list")
        tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
        assert EXPECTED_TOOLS.issubset(tool_names)

        # 1. 创建项目：自动布局 + 自动补标 estimate
        is_err, created = client.call_tool(
            "create_vsm_project",
            {
                "name": "MCP 测试产线",
                "description": "自动化端到端验证",
                "customer_demand_per_day": 300,
                "available_time_sec_per_day": 28800,
                "graph": _build_sample_graph(),
            },
        )
        assert not is_err
        proj_id = created["project_id"]
        main_alt_id = created["alternative_id"]
        assert created["annotated_estimate_nodes"] == 5  # proc-2 已有 stopwatch，其余 5 个节点补标 estimate
        assert created["kpis"]["takt_time_sec"] == 96.0
        assert created["kpis"]["bottleneck_label"] == "CNC 加工"

        # 2. 列表与方案读取校验坐标自动排布与来源标签
        is_err, listed = client.call_tool("list_projects", {"include_alternatives": True})
        assert not is_err and listed["count"] == 1
        assert listed["projects"][0]["id"] == proj_id

        is_err, alt_detail = client.call_tool("get_alternative", {"alternative_id": main_alt_id})
        assert not is_err
        pos_by_id = {n["id"]: n["position"] for n in alt_detail["alternative"]["graph"]["nodes"]}
        data_by_id = {n["id"]: n["data"] for n in alt_detail["alternative"]["graph"]["nodes"]}
        assert pos_by_id["sup-1"]["x"] < pos_by_id["proc-1"]["x"] < pos_by_id["proc-2"]["x"] < pos_by_id["cust-1"]["x"]
        assert data_by_id["proc-1"]["dataSource"] == "estimate"
        assert data_by_id["proc-2"]["dataSource"] == "stopwatch"

        # 3. 主基线保护检查
        is_err, err_msg = client.call_tool(
            "patch_alternative_graph",
            {
                "alternative_id": main_alt_id,
                "upsert_nodes": [
                    {
                        "id": "proc-1",
                        "type": "process",
                        "position": pos_by_id["proc-1"],
                        "data": {**data_by_id["proc-1"], "cycleTimeSec": 60},
                    }
                ],
            },
        )
        assert is_err and "主基线" in err_msg

        # 4. 克隆改善方案并增量修改瓶颈参数
        is_err, cloned = client.call_tool(
            "clone_alternative",
            {"alternative_id": main_alt_id, "name": "To-Be 瓶颈改善"},
        )
        assert not is_err
        tobe_id = cloned["cloned_alternative"]["id"]

        is_err, patched = client.call_tool(
            "patch_alternative_graph",
            {
                "alternative_id": tobe_id,
                "upsert_nodes": [
                    {
                        "id": "proc-1",
                        "type": "process",
                        "position": pos_by_id["proc-1"],
                        "data": {**data_by_id["proc-1"], "cycleTimeSec": 55, "changeoverTimeSec": 600},
                    },
                    {
                        "id": "inv-1",
                        "type": "supermarket",
                        "position": pos_by_id["inv-1"],
                        "data": {**data_by_id["inv-1"], "quantity": 180, "safetyStock": 500, "maxCapacity": 1000},
                    },
                ],
            },
        )
        assert not is_err
        assert patched["kpis"]["total_lead_time_days"] < created["kpis"]["total_lead_time_days"]

        # 4.5 渐进式节点发现与单节点详情查询
        is_err, all_nodes = client.call_tool("list_alternative_nodes", {"alternative_id": tobe_id})
        assert not is_err and all_nodes["matched_count"] == 6
        is_err, proc_nodes = client.call_tool(
            "list_alternative_nodes",
            {"alternative_id": tobe_id, "node_types": ["process"]},
        )
        assert not is_err and [n["id"] for n in proc_nodes["nodes"]] == ["proc-1", "proc-2"]
        assert proc_nodes["nodes"][0]["downstream_ids"] == ["inv-1"]

        is_err, node_detail = client.call_tool(
            "get_node_detail",
            {"alternative_id": tobe_id, "node_ids": ["proc-1", "inv-1"], "include_static_metric": True},
        )
        assert not is_err and node_detail["count"] == 2
        assert node_detail["nodes"][0]["static_metric"]["node_id"] == "proc-1"
        assert node_detail["nodes"][1]["data"]["safetyStock"] == 500

        is_err, missing_err = client.call_tool(
            "get_node_detail",
            {"alternative_id": tobe_id, "node_ids": ["not-exist-node"]},
        )
        assert is_err and "节点不存在" in missing_err

        # 5. 无状态 KPI 计算与单方案仿真（默认省略原始时序）
        is_err, stateless_kpi = client.call_tool(
            "calculate_vsm_kpis",
            {
                "graph": _build_sample_graph(),
                "customer_demand_per_day": 300,
                "available_time_sec_per_day": 28800,
            },
        )
        assert not is_err and stateless_kpi["kpis"]["bottleneck_label"] == "CNC 加工"

        for aid in (main_alt_id, tobe_id):
            is_err, sim_out = client.call_tool(
                "run_discrete_simulation",
                {
                    "alternative_id": aid,
                    "config": {"sim_days": 8, "warmup_days": 2, "replications": 2, "base_seed": 42},
                    "save_run": True,
                },
            )
            assert not is_err
            assert sim_out["saved"] is True
            assert sim_out["result"]["avg_daily_throughput"] > 0
            assert sim_out["result"]["timeseries_omitted"] is True
            assert "wip_series" not in sim_out["result"]
            assert "daily_series" not in sim_out["result"]

        # 5.1 显式请求附带原始时序数组
        is_err, sim_full = client.call_tool(
            "run_discrete_simulation",
            {
                "alternative_id": tobe_id,
                "config": {"sim_days": 8, "warmup_days": 2, "replications": 2, "base_seed": 42},
                "save_run": True,
                "include_timeseries": True,
            },
        )
        assert not is_err
        assert len(sim_full["result"]["wip_series"]) > 0
        assert len(sim_full["result"]["daily_series"]) == 8

        # 5.2 摘要查询（支持按阻塞/利用率等排序，不重新跑仿真）
        is_err, sim_summary = client.call_tool(
            "query_simulation_summary",
            {
                "alternative_id": tobe_id,
                "sort_processes_by": "blocked",
                "top_n": 1,
            },
        )
        assert not is_err
        assert len(sim_summary["process_loss_ranking"]) == 1
        assert "scrap_units_vs_rework_units" in sim_summary["metric_definitions"]
        assert "wip_series" not in sim_summary

        # 5.3 确定性 Python 时序诊断（安全库存越限、断货与日产出异常）
        is_err, ts_diag = client.call_tool(
            "diagnose_simulation_timeseries",
            {
                "alternative_id": tobe_id,
                "scope": "all",
                "node_ids": ["inv-1"],
                "output_threshold_pct": 95.0,
                "top_worst_days": 3,
                "exclude_warmup": True,
            },
        )
        assert not is_err
        assert len(ts_diag["buffer_alerts"]) == 1
        inv1_alert = ts_diag["buffer_alerts"][0]
        assert inv1_alert["node_id"] == "inv-1"
        assert inv1_alert["safety_stock"] == 500.0
        assert inv1_alert["below_safety_stock_count"] is not None and inv1_alert["below_safety_stock_count"] > 0
        assert len(inv1_alert["below_safety_stock_intervals"]) >= 1
        assert ts_diag["daily_anomalies"]["evaluated_days"] == 6
        assert len(ts_diag["daily_anomalies"]["worst_days"]) <= 3

        # 5.4 工厂物理学流动诊断（统一计量边界 + 利特尔自检 + 适用性门禁）
        is_err, flow = client.call_tool(
            "diagnose_flow_physics",
            {"alternative_id": tobe_id, "boundary": "manufacturing"},
        )
        assert not is_err, flow
        assert flow["data_source_mode"] == "simulation"
        assert flow["boundary"] == "manufacturing"
        assert flow["simulation_run_id"]
        assert flow["core"]["rb_per_day"] > 0
        assert flow["core"]["w0_units"] > 0
        assert flow["littles_law"]["status"] in {
            "consistent",
            "transient_drift",
            "inconsistent",
            "skipped_inferred_ct",
            "skipped_legacy_sim",
        }
        assert flow["applicability"]["level"] in {"high", "reference", "restricted"}
        assert flow["curves"] == []
        assert isinstance(flow["findings"], list)

        is_err, flow_dlv = client.call_tool(
            "diagnose_flow_physics",
            {"alternative_id": tobe_id, "boundary": "delivery"},
        )
        assert not is_err
        assert flow_dlv["boundary"] == "delivery"

        # 5.5 WIP 控投扫描实验（CONWIP）：同步执行、结果不落库
        is_err, sweep = client.call_tool(
            "run_wip_sweep_experiment",
            {
                "alternative_id": tobe_id,
                "sim_config": {"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42},
                "wip_points": [2, 8],
                "target_service_level_pct": 95.0,
            },
        )
        assert not is_err, sweep
        assert sweep["boundary"] == "manufacturing"
        assert [p["wip_cap"] for p in sweep["points"]] == [2, 8]
        for point in sweep["points"]:
            assert {"wip_cap", "th_mean", "ct_mean_days", "service_level_pct", "stalled"} <= set(point)
        assert sweep["saved"] is False
        assert sweep["recommendation"]["target_achievable"] in {True, False}
        assert isinstance(sweep["notes"], list) and sweep["notes"]
        assert "avg_wip_observed" in sweep["metric_definitions"]

        # 补交口径目标：宽限期队列口径 + 欠交完成率门槛，与即时满足率联合判定
        is_err, sweep_bo = client.call_tool(
            "run_wip_sweep_experiment",
            {
                "alternative_id": tobe_id,
                "sim_config": {"sim_days": 6, "warmup_days": 1, "replications": 2, "base_seed": 42},
                "wip_points": [2, 8],
                "target_service_level_pct": 90.0,
                "target_final_delivery_rate_pct": 90.0,
                "backorder_grace_days": 1.0,
            },
        )
        assert not is_err, sweep_bo
        assert sweep_bo["recommendation"]["target_final_delivery_rate_pct"] == 90.0
        assert sweep_bo["recommendation"]["backorder_grace_days"] == 1.0
        assert sweep_bo["recommendation"]["min_backorder_clear_rate_pct"] == 80.0
        assert "final_delivery_rate_cohort_pct" in sweep_bo["metric_definitions"]
        assert "backorder_incomplete" in sweep_bo["metric_definitions"]
        for point in sweep_bo["points"]:
            assert point["final_delivery_rate_cohort_pct"] is not None
            assert point["backorder_clear_rate_pct"] is not None

        # 关闭欠交模型时启用补交口径目标：直接报错（与 REST / 引擎同一条校验）
        is_err, no_backorder = client.call_tool(
            "run_wip_sweep_experiment",
            {
                "alternative_id": tobe_id,
                "sim_config": {
                    "sim_days": 6,
                    "warmup_days": 1,
                    "replications": 1,
                    "enable_backorder": False,
                },
                "wip_points": [2],
                "target_final_delivery_rate_pct": 90.0,
            },
        )
        assert is_err and "enable_backorder" in no_backorder

        # 扫描点由与 REST 同一套 Schema 拦截（非整数直接报参数校验失败）
        is_err, bad_points = client.call_tool(
            "run_wip_sweep_experiment",
            {"alternative_id": tobe_id, "wip_points": [1.9]},
        )
        assert is_err and "参数校验失败" in bad_points

        # 6. 多方案静态 + 仿真对比
        is_err, cmp_out = client.call_tool(
            "compare_alternatives",
            {
                "project_id": proj_id,
                "include_simulation": True,
                "use_latest_saved_sim": True,
            },
        )
        assert not is_err
        assert len(cmp_out["static_compare"]["items"]) == 2
        assert len(cmp_out["simulation_compare"]["items"]) == 2

        # 7. 韧性评估
        is_err, res_out = client.call_tool(
            "run_resilience_analysis",
            {
                "alternative_id": tobe_id,
                "name": "CNC 故障韧性测试",
                "disruption": {
                    "disruption_type": "machine_breakdown",
                    "target_node_id": "proc-1",
                    "start_day": 3.0,
                    "duration_days": 2.0,
                    "severity": 1.0,
                },
                "sim_days": 8.0,
                "warmup_days": 2.0,
                "replications": 2,
                "compare_strategies": False,
                "save_scenario": True,
            },
        )
        assert not is_err
        assert 0.0 <= res_out["result"]["resilience_score"] <= 100.0
        assert res_out["saved"] is True

        # 8. 导出 JSON 与 Excel 报告到 output/（验证路径安全并清理临时导出文件）
        for fmt, fname in (("json", "_mcp_test_export.vsm.json"), ("excel", "_mcp_test_export.xlsx")):
            is_err, exp_out = client.call_tool(
                "export_alternative_artifact",
                {"alternative_id": tobe_id, "format": fmt, "filename": fname},
            )
            assert not is_err
            exp_path = Path(exp_out["file_path"]).resolve()
            exported_files.append(exp_path)
            assert exp_path.is_relative_to(OUTPUT_DIR.resolve())
            assert exp_path.exists() and exp_out["size_bytes"] > 0

        rc = client.close()
        assert rc == 0
    finally:
        for f in exported_files:
            if f.exists():
                f.unlink()
        if client.proc.poll() is None:
            client.proc.kill()
