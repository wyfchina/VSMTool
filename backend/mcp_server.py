"""VSMTool 本地零依赖 MCP Server（基于 Python 标准库 stdio JSON-RPC 2.0）。

直接复用 backend 的 Pydantic 校验、静态 KPI 引擎、SimPy 离散仿真引擎、
多方案对比、韧性扰动分析与 Excel/JSON 导出能力，供 AI 客户端原生建模与仿真验证。

运行方式：
    python -m backend.mcp_server
"""

from __future__ import annotations

import json
import os
import re
import sys
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field, ValidationError, ValidationInfo, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.comparison import compare_alternatives as run_compare_alternatives
from backend.comparison import compare_simulations as run_compare_simulations
from backend.config import OUTPUT_DIR
from backend.db import get_session_factory, init_db
from backend.excel_io import export_alternative_to_xlsx
from backend.factory_physics import run_wip_sweep_experiment
from backend.flow_diagnostics_service import build_flow_diagnostics_for_alternative
from backend.input_snapshot import ensure_input_snapshot, prune_orphan_snapshots
from backend.kpi_engine import DATA_SOURCE_NODE_TYPES, MATERIAL_FLOW_KINDS, VALID_DATA_SOURCES
from backend.kpi_engine import calculate_vsm_kpis as engine_calculate_vsm_kpis
from backend.models import (
    Alternative,
    InformationFlowModel,
    Product,
    Project,
    ResilienceScenario,
    ShiftCalendar,
    SimulationRun,
)
from backend.resilience_engine import compare_resilience_strategies, validate_disruption_target
from backend.resilience_engine import run_resilience_analysis as engine_run_resilience
from backend.routes import (
    _parse_shift_calendar,
    _project_cal_map,
    _prune_old_simulation_runs,
    _to_alt_out,
    _to_project_out,
)
from backend.schemas import (
    DisruptionSpec,
    NodeType,
    Position,
    ProductCreate,
    ProductOut,
    ResilienceCompareRequest,
    ResilienceRequest,
    SimulationConfigIn,
    SimulationResultOut,
    VsmEdge,
    VsmGraph,
    VsmNode,
    WipSweepRequest,
    _reject_bool_for_int,
    validate_wip_sweep_backorder_target,
    validate_wip_sweep_sim_config,
)
from backend.seed import ensure_default_shift_calendars
from backend.sim_cache import build_sim_fingerprint, find_reusable_run
from backend.sim_engine import run_discrete_simulation as engine_run_discrete_simulation

MCP_PROTOCOL_DEFAULT = "2024-11-05"
SERVER_INFO = {"name": "vsmtool", "version": "1.0.0"}


def _log(msg: str) -> None:
    """仅向 stderr 输出诊断信息，避免污染 stdout JSON-RPC 通道。"""
    sys.stderr.write(f"[vsmtool-mcp] {msg}\n")
    sys.stderr.flush()


def _is_zero_pos(pos: Position) -> bool:
    return abs(float(pos.x)) < 1e-6 and abs(float(pos.y)) < 1e-6


def _annotate_ai_estimate_source(graph: VsmGraph) -> tuple[VsmGraph, int]:
    """为缺失或非法参数来源的业务节点自动补充 estimate 标记与估算说明。"""
    annotated = 0
    for node in graph.nodes:
        if node.type not in DATA_SOURCE_NODE_TYPES:
            continue
        data = dict(node.data or {})
        src = str(data.get("dataSource") or "").strip()
        if src not in VALID_DATA_SOURCES:
            data["dataSource"] = "estimate"
            if not str(data.get("dataSourceNote") or "").strip():
                data["dataSourceNote"] = "AI 建模默认估算，待现场实测或系统导数校准"
            node.data = data
            annotated += 1
    return graph, annotated


def _auto_layout_graph(graph: VsmGraph, force: bool = False) -> VsmGraph:
    """按 Kahn 拓扑分层自动排布未指定坐标的节点（从左到右：供应商→仓储→工序→客户）。"""
    if not graph.nodes:
        return graph

    need_nodes = (
        {n.id for n in graph.nodes}
        if force or all(_is_zero_pos(n.position) for n in graph.nodes)
        else {n.id for n in graph.nodes if _is_zero_pos(n.position)}
    )
    if not need_nodes:
        return graph

    material_types = {
        "supplier",
        "inventory",
        "supermarket",
        "fifo_lane",
        "process",
        "assembly_process",
        "lead_process",
        "transport_node",
        "internal_transport",
        "customer",
    }
    mat_ids = [n.id for n in graph.nodes if n.type in material_types]
    mat_set = set(mat_ids)

    adj: dict[str, list[str]] = defaultdict(list)
    indeg: dict[str, int] = {nid: 0 for nid in mat_ids}
    seen_pairs: set[tuple[str, str]] = set()
    for edge in graph.edges:
        kind = str((edge.data or {}).get("flowKind") or "push")
        if kind not in MATERIAL_FLOW_KINDS:
            continue
        if edge.source in mat_set and edge.target in mat_set and edge.source != edge.target:
            pair = (edge.source, edge.target)
            if pair not in seen_pairs:
                seen_pairs.add(pair)
                adj[edge.source].append(edge.target)
                indeg[edge.target] += 1

    # Kahn 拓扑分层；存在环路时降级并追加剩余节点到后续列
    layer: dict[str, int] = {}
    q: deque[str] = deque([nid for nid in mat_ids if indeg[nid] == 0])
    while q:
        u = q.popleft()
        cur_layer = layer.get(u, 0)
        layer.setdefault(u, cur_layer)
        for v in adj.get(u, []):
            layer[v] = max(layer.get(v, 0), cur_layer + 1)
            indeg[v] -= 1
            if indeg[v] == 0:
                q.append(v)

    max_layer = max(layer.values(), default=0)
    for nid in mat_ids:
        if nid not in layer:
            max_layer += 1
            layer[nid] = max_layer

    layer_groups: dict[int, list[VsmNode]] = defaultdict(list)
    node_map = {n.id: n for n in graph.nodes}
    for nid in mat_ids:
        layer_groups[layer[nid]].append(node_map[nid])

    for col_idx, col_nodes in layer_groups.items():
        total_rows = len(col_nodes)
        for row_idx, node in enumerate(col_nodes):
            if node.id not in need_nodes:
                continue
            if node.type == "supplier":
                x = 60.0 + col_idx * 240.0
                y = 130.0 + row_idx * 150.0
            else:
                offset = (row_idx - (total_rows - 1) / 2.0) * 165.0
                x = 60.0 + col_idx * 240.0
                y = max(140.0, 340.0 + offset)
            node.position = Position(x=round(x, 1), y=round(y, 1))

    # 辅助节点（控制中心、平准化、工人池、Kaizen/批注）分布到上方或下方安全区
    top_aux_idx = 0
    bottom_aux_idx = 0
    for node in graph.nodes:
        if node.id not in need_nodes or node.type in material_types:
            continue
        if node.type in {"control", "heijunka"}:
            node.position = Position(x=480.0 + top_aux_idx * 260.0, y=35.0)
            top_aux_idx += 1
        elif node.type == "worker_pool":
            node.position = Position(x=180.0 + bottom_aux_idx * 240.0, y=540.0)
            bottom_aux_idx += 1
        else:
            node.position = Position(x=320.0 + top_aux_idx * 240.0, y=155.0)
            top_aux_idx += 1

    return graph


def _get_project_or_raise(db: Session, project_id: str) -> Project:
    stmt = (
        select(Project)
        .where(Project.id == project_id)
        .options(
            selectinload(Project.alternatives),
            selectinload(Project.products),
            selectinload(Project.shift_calendars),
        )
    )
    proj = db.scalar(stmt)
    if proj is None:
        raise ValueError(f"项目不存在：{project_id}")
    return proj


def _get_alt_or_raise(db: Session, alt_id: str) -> Alternative:
    alt = db.get(Alternative, alt_id)
    if alt is None:
        raise ValueError(f"方案不存在：{alt_id}")
    return alt


def _resolve_daily_sec_override(db: Session, project_id: str, shift_calendar_id: str | None) -> float | None:
    if not shift_calendar_id:
        return None
    cal = db.get(ShiftCalendar, shift_calendar_id)
    if cal is None or cal.project_id != project_id:
        raise ValueError(f"指定的班次日历不存在或不属于当前项目：{shift_calendar_id}")
    return _parse_shift_calendar(cal).daily_working_sec


def _sanitize_export_filename(raw_name: str, default_stem: str, ext: str) -> str:
    base = Path(raw_name).name.strip() if raw_name else default_stem
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(". ")
    if not safe:
        safe = "vsm_export"
    if not safe.lower().endswith(ext.lower()):
        safe = f"{safe}{ext}"
    return safe


def _build_material_adjacency(graph: VsmGraph) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """仅基于物料流连线构建每个节点的上游与下游节点 ID 邻接表（去重保序）。"""
    upstream: dict[str, list[str]] = defaultdict(list)
    downstream: dict[str, list[str]] = defaultdict(list)
    for edge in graph.edges:
        kind = str((edge.data or {}).get("flowKind") or "push")
        if kind not in MATERIAL_FLOW_KINDS:
            continue
        if edge.target not in downstream[edge.source]:
            downstream[edge.source].append(edge.target)
        if edge.source not in upstream[edge.target]:
            upstream[edge.target].append(edge.source)
    return upstream, downstream


def _load_simulation_run(db: Session, alt_id: str, run_id: str | None) -> tuple[SimulationRun, SimulationResultOut]:
    """读取指定或最新一条已完成仿真记录。"""
    if run_id:
        run = db.get(SimulationRun, run_id)
        if run is None or run.alternative_id != alt_id:
            raise ValueError(f"仿真记录不存在或不属于方案 {alt_id}：{run_id}")
    else:
        run = db.scalar(
            select(SimulationRun)
            .where(SimulationRun.alternative_id == alt_id)
            .order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
            .limit(1)
        )
        if run is None:
            raise ValueError(f"方案 {alt_id} 尚无已保存的仿真记录，请先调用 run_discrete_simulation")
    return run, SimulationResultOut.model_validate(json.loads(run.result_json))


def _optional_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _build_sample_intervals(hits: list[tuple[int, float, float]]) -> list[dict[str, Any]]:
    """将按原采样下标连续命中的 (idx, day, value) 归并为起止天数区间。"""
    if not hits:
        return []
    intervals: list[dict[str, Any]] = []
    cur_idx, start_day, first_val = hits[0]
    end_day = start_day
    min_v = first_val
    max_v = first_val
    count = 1
    for idx, day, val in hits[1:]:
        if idx == cur_idx + 1:
            cur_idx = idx
            end_day = day
            min_v = min(min_v, val)
            max_v = max(max_v, val)
            count += 1
        else:
            intervals.append(
                {
                    "start_day": start_day,
                    "end_day": end_day,
                    "sample_points": count,
                    "min_value": round(min_v, 2),
                    "max_value": round(max_v, 2),
                }
            )
            cur_idx = idx
            start_day = day
            end_day = day
            min_v = val
            max_v = val
            count = 1
    intervals.append(
        {
            "start_day": start_day,
            "end_day": end_day,
            "sample_points": count,
            "min_value": round(min_v, 2),
            "max_value": round(max_v, 2),
        }
    )
    return intervals


# ---------- MCP 工具入参模型 ----------


class ListProjectsIn(BaseModel):
    include_alternatives: bool = Field(default=True, description="是否在每个项目中返回方案摘要列表")


class GetAlternativeIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="方案 ID")
    include_kpis: bool = Field(default=True, description="是否同步计算并返回静态 KPI、瓶颈与校验提示")


class CreateVsmProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=200, description="项目名称")
    description: str = Field(default="", description="项目背景或产线说明")
    customer_demand_per_day: float = Field(default=400.0, gt=0, description="日客户需求量（件/天）")
    available_time_sec_per_day: float = Field(default=28800.0, gt=0, description="日净可用工作时间（秒/天）")
    alternative_name: str = Field(default="现状图（As-Is）", min_length=1, max_length=200, description="初始主基线方案名称")
    alternative_description: str = Field(default="AI 生成初始基线方案", description="初始主基线方案说明")
    graph: VsmGraph = Field(description="初始价值流图谱（nodes 与 edges）")
    products: list[ProductCreate] = Field(default_factory=list, description="可选：多产品族明细列表")
    auto_layout: bool = Field(default=True, description="节点坐标未指定或全为 (0,0) 时自动按拓扑分层排版")


class CloneAlternativeIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="源方案 ID")
    name: str = Field(min_length=1, max_length=200, description="新派生方案名称")
    description: str = Field(default="", description="新方案说明")


class PatchAlternativeGraphIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    allow_edit_main: bool = Field(
        default=False,
        description="安全开关：目标方案为主基线（is_main=True）时默认拒绝修改，仅用户明确授权时设为 True",
    )
    name: str | None = Field(default=None, min_length=1, max_length=200, description="可选：更新方案名称")
    description: str | None = Field(default=None, description="可选：更新方案说明")
    customer_demand_per_day: float | None = Field(default=None, gt=0, description="可选：更新方案日需求量（件/天）")
    available_time_sec_per_day: float | None = Field(default=None, gt=0, description="可选：更新方案日有效工时（秒/天）")
    upsert_nodes: list[VsmNode] = Field(default_factory=list, description="按 node.id 新增或覆盖节点")
    remove_node_ids: list[str] = Field(default_factory=list, description="待删除节点 ID（自动级联清理悬空连线）")
    upsert_edges: list[VsmEdge] = Field(default_factory=list, description="按 edge.id 新增或覆盖连线")
    remove_edge_ids: list[str] = Field(default_factory=list, description="待删除连线 ID")
    replace_graph: VsmGraph | None = Field(default=None, description="可选：整图替换（传入时忽略增量节点/连线列表）")
    auto_layout: bool = Field(default=True, description="自动为缺少坐标的新增节点分配合适位置")


class CalculateVsmKpisIn(BaseModel):
    alternative_id: str | None = Field(default=None, description="已保存方案 ID（与 graph 二选一）")
    graph: VsmGraph | None = Field(default=None, description="无状态预览计算的 VSM 图谱（与 alternative_id 二选一）")
    customer_demand_per_day: float | None = Field(default=None, gt=0, description="日客户需求量（未传 alternative_id 时必填）")
    available_time_sec_per_day: float | None = Field(default=None, gt=0, description="日净可用工时（秒/天，未传 alternative_id 时必填）")


class ListAlternativeNodesIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    node_types: list[NodeType] | None = Field(
        default=None,
        description="可选：按节点类型过滤（如 ['process', 'supermarket']）；不传则返回全部节点轻量索引",
    )


class GetNodeDetailIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    node_ids: list[str] = Field(min_length=1, max_length=10, description="待查询节点 ID 列表（1–10 个）")
    include_static_metric: bool = Field(
        default=True,
        description="是否附带后端静态 KPI 引擎计算的节点有效周期、负荷率、EPEI、BOM 倍率及关联告警",
    )


class RunDiscreteSimulationIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    config: SimulationConfigIn = Field(default_factory=SimulationConfigIn, description="离散仿真参数配置")
    save_run: bool = Field(default=True, description="是否将仿真结果持久化到项目历史（供 Web 端与后续对比复用）")
    include_timeseries: bool = Field(
        default=False,
        description="是否在返回体中附带完整 wip_series 与 daily_series 原始数组；默认 False 以防大 JSON 撑爆上下文，完整时序仍随 save_run=True 入库供 diagnose_simulation_timeseries 查询",
    )


class QuerySimulationSummaryIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    run_id: str | None = Field(default=None, description="可选：指定仿真运行 ID；不传则读取最新一次已保存仿真")
    sort_processes_by: Literal[
        "utilization",
        "blocked",
        "starved",
        "breakdown",
        "changeover",
        "rework",
        "scrap",
        "working",
        "foreign_working",
    ] = Field(default="utilization", description="工序排行排序维度，默认按综合利用率 utilization 降序")
    top_n: int = Field(default=5, ge=1, le=50, description="返回排序后的前 N 个工序明细")


class DiagnoseSimulationTimeseriesIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    run_id: str | None = Field(default=None, description="可选：指定仿真运行 ID；不传则读取最新一次已保存仿真")
    scope: Literal["all", "buffer_alerts", "daily_anomalies"] = Field(
        default="all",
        description="诊断范围：buffer_alerts（缓冲断货/低于安全库存/满容阻塞）、daily_anomalies（日产出跌坡与缺货）或 all",
    )
    node_ids: list[str] | None = Field(default=None, description="可选：仅诊断指定缓冲节点 ID 列表")
    output_threshold_pct: float = Field(
        default=95.0,
        ge=1.0,
        le=100.0,
        description="判定日产出偏低的阈值（占目标日需求百分比，默认 95%）",
    )
    top_worst_days: int = Field(default=5, ge=1, le=30, description="返回最差缺货/低产天数明细上限")
    exclude_warmup: bool = Field(
        default=True,
        description="是否剔除预热期 warmup_days 以内的采样点再做告警统计（推荐 True）",
    )


class DiagnoseFlowPhysicsIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    boundary: Literal["manufacturing", "delivery", "custom_range"] = Field(
        default="manufacturing",
        description="计量边界：manufacturing（首道工序入口→末端工序出口）/ delivery（供应商入库→客户发货）/ custom_range（度量起终点诱导子图；未配置度量点时回退制造边界）",
    )
    simulation_run_id: str | None = Field(
        default=None,
        description="可选：指定仿真运行 ID（须已完成且结果非空，否则报错）；不传则读取最新一次已完成且有结果的仿真；无仿真记录时按静态口径估算",
    )
    subrange_start_id: str | None = Field(
        default=None, description="可选：显式子区间起点节点 ID（须与 subrange_end_id 成对给出）"
    )
    subrange_end_id: str | None = Field(default=None, description="可选：显式子区间终点节点 ID")
    include_curves: bool = Field(
        default=False,
        description=(
            "是否在返回体中携带三条基准曲线采样点（Best / PWC / Worst 的吞吐与流动时间随在制品变化，V1.2 T2.1 起提供）；"
            "默认不返回以控制体积。整改 B5（P2-04）：本字段只控制序列化，**不再隐式绕过受限拓扑门禁**——"
            "受限拓扑下即使 include_curves=true 也不返回曲线，除非同时传 force_curves=true"
        ),
    )
    force_curves: bool = Field(
        default=False,
        description=(
            "是否强制在受限拓扑（装配合流 / 返工环 / 共享工人池 / 单位不可比等）下也输出基准曲线；"
            "仅供专家复核使用，输出需显式声明为受限口径"
        ),
    )
    include_all_processes: bool = Field(
        default=False,
        description=(
            "是否返回全部工序的波动与排队估算（process_variability，V1.2 T2.2 起提供）；"
            "默认仅返回前 5 道工序"
        ),
    )


class RunWipSweepExperimentIn(WipSweepRequest):
    """MCP 入参：复用 REST 的 WipSweepRequest（同一套扫描点与目标校验），再加方案 ID。"""

    alternative_id: str = Field(min_length=1, description="目标方案 ID")


class CompareAlternativesIn(BaseModel):
    project_id: str = Field(min_length=1, description="项目 ID")
    alternative_ids: list[str] | None = Field(default=None, description="可选：参与对比的方案 ID 子集，默认对比全部方案")
    baseline_id: str | None = Field(default=None, description="可选：参照基线方案 ID，默认为主基线 is_main=True")
    include_simulation: bool = Field(default=False, description="是否同时执行/读取各方案离散仿真指标对比")
    use_latest_saved_sim: bool = Field(
        default=True, description="include_simulation=True 时优先复用输入指纹一致的已存仿真结果"
    )
    sim_config: SimulationConfigIn = Field(default_factory=SimulationConfigIn, description="缺少缓存时运行仿真使用的参数")


class RunResilienceAnalysisIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    name: str = Field(default="AI 断链韧性评估", min_length=1, max_length=200, description="韧性情景名称")
    disruption: DisruptionSpec = Field(description="扰动注入配置（类型、目标节点、开始天、持续天数、强度）")
    sim_days: float = Field(default=20.0, ge=5.0, le=90.0, description="仿真总天数")
    warmup_days: float = Field(default=2.0, ge=0.0, le=20.0, description="预热天数")
    replications: int = Field(default=3, ge=1, le=20, description="随机重复次数")
    base_seed: int = Field(default=42, ge=0, le=1_000_000, description="基础随机种子")
    shift_calendar_id: str | None = Field(default=None, description="可选：覆盖全线的班次日历 ID")
    ct_cv: float = Field(default=0.08, ge=0.0, le=0.5, description="周期时间变异系数（默认 0.08）")
    mttr_min: float = Field(default=20.0, ge=1.0, le=480.0, description="平均修复时间（分钟，默认 20）")
    enable_breakdowns: bool = Field(default=True, description="是否启用设备故障")
    enable_rework: bool = Field(default=False, description="是否启用返修")
    enable_backorder: bool = Field(default=True, description="是否启用欠交补交（缺货入队、到货优先补交）")
    compare_strategies: bool = Field(default=False, description="是否同时横向对比四类默认抗风险缓解对策")
    save_scenario: bool = Field(default=True, description="是否将单情景韧性结果持久化到数据库")

    @field_validator("replications", "base_seed", mode="before")
    @classmethod
    def _reject_bool_ints(cls, value: object, info: ValidationInfo) -> object:
        """整改 C4（R2-04）：布尔值不得当作复制次数 / 随机种子（与 REST、仿真配置同一口径）。"""
        return _reject_bool_for_int(value, info.field_name)


class ExportAlternativeArtifactIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="待导出方案 ID")
    format: Literal["json", "excel"] = Field(default="json", description="导出格式：json 或 excel")
    filename: str | None = Field(default=None, description="可选：自定义文件名（统一写入项目 output/ 目录）")


# ---------- MCP 工具实现 ----------


def tool_list_projects(args: ListProjectsIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        stmt = (
            select(Project)
            .options(
                selectinload(Project.alternatives),
                selectinload(Project.products),
                selectinload(Project.shift_calendars),
            )
            .order_by(Project.updated_at.desc())
        )
        projs = list(db.scalars(stmt).all())
        items = []
        for p in projs:
            p_out = _to_project_out(p).model_dump(mode="json")
            if not args.include_alternatives:
                p_out.pop("alternatives", None)
            items.append(p_out)
        return {"count": len(items), "projects": items}


def tool_get_alternative(args: GetAlternativeIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        alt_out = _to_alt_out(alt)
        res: dict[str, Any] = {
            "alternative": alt_out.model_dump(mode="json"),
            "project_name": proj.name,
            "products": [ProductOut.model_validate(p).model_dump(mode="json") for p in proj.products],
            "shift_calendars": [_parse_shift_calendar(c).model_dump(mode="json") for c in proj.shift_calendars],
        }
        if args.include_kpis:
            kpis = engine_calculate_vsm_kpis(
                graph=alt_out.graph,
                customer_demand_per_day=alt.customer_demand_per_day,
                available_time_sec_per_day=alt.available_time_sec_per_day,
                shift_calendars=_project_cal_map(proj),
                products=[ProductOut.model_validate(p) for p in proj.products],
            )
            res["kpis"] = kpis.model_dump(mode="json")
        return res


def tool_create_vsm_project(args: CreateVsmProjectIn) -> dict[str, Any]:
    init_db()
    graph = VsmGraph.model_validate(args.graph.model_dump())
    graph, annotated_count = _annotate_ai_estimate_source(graph)
    if args.auto_layout:
        graph = _auto_layout_graph(graph)

    with get_session_factory()() as db:
        proj = Project(
            name=args.name,
            description=args.description,
            customer_demand_per_day=args.customer_demand_per_day,
            available_time_sec_per_day=args.available_time_sec_per_day,
        )
        db.add(proj)
        db.flush()

        for prod in args.products:
            db.add(
                Product(
                    project_id=proj.id,
                    name=prod.name,
                    sku_code=prod.sku_code,
                    daily_demand=prod.daily_demand,
                    mix_ratio=prod.mix_ratio,
                )
            )

        alt = Alternative(
            project_id=proj.id,
            name=args.alternative_name,
            description=args.alternative_description,
            is_main=True,
            sort_index=0,
            customer_demand_per_day=args.customer_demand_per_day,
            available_time_sec_per_day=args.available_time_sec_per_day,
            graph_json=graph.model_dump_json(),
        )
        db.add(alt)
        db.commit()
        ensure_default_shift_calendars(db, proj.id)

        proj = _get_project_or_raise(db, proj.id)
        products_out = [ProductOut.model_validate(p) for p in proj.products]
        kpis = engine_calculate_vsm_kpis(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            shift_calendars=_project_cal_map(proj),
            products=products_out,
        )
        return {
            "project_id": proj.id,
            "project_name": proj.name,
            "alternative_id": alt.id,
            "alternative_name": alt.name,
            "is_main": alt.is_main,
            "node_count": len(graph.nodes),
            "edge_count": len(graph.edges),
            "annotated_estimate_nodes": annotated_count,
            "kpis": kpis.model_dump(mode="json"),
        }


def tool_clone_alternative(args: CloneAlternativeIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        src = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, src.project_id)
        next_idx = max((a.sort_index for a in proj.alternatives), default=-1) + 1
        cloned = Alternative(
            project_id=src.project_id,
            name=args.name,
            description=args.description or f"复制自：{src.name}",
            is_main=False,
            sort_index=next_idx,
            customer_demand_per_day=src.customer_demand_per_day,
            available_time_sec_per_day=src.available_time_sec_per_day,
            graph_json=src.graph_json,
        )
        db.add(cloned)
        db.flush()
        vsm4 = db.scalar(
            select(InformationFlowModel).where(InformationFlowModel.alternative_id == src.id)
        )
        if vsm4 is not None:
            db.add(
                InformationFlowModel(
                    alternative_id=cloned.id,
                    model_json=vsm4.model_json,
                    digital_score=vsm4.digital_score,
                )
            )
        db.commit()
        db.refresh(cloned)
        return {"cloned_alternative": _to_alt_out(cloned).model_dump(mode="json")}


def tool_patch_alternative_graph(args: PatchAlternativeGraphIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        if alt.is_main and not args.allow_edit_main:
            raise ValueError(
                f"方案「{alt.name}」为主基线（is_main=True），默认禁止直接修改。"
                "请先调用 clone_alternative 派生改善方案，或在用户明确确认后设置 allow_edit_main=True。"
            )

        proj = _get_project_or_raise(db, alt.project_id)
        if args.replace_graph is not None:
            graph = VsmGraph.model_validate(args.replace_graph.model_dump())
        else:
            graph = VsmGraph.model_validate(json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'))
            remove_nodes = set(args.remove_node_ids)
            nodes_by_id = {n.id: n for n in graph.nodes if n.id not in remove_nodes}
            for node in args.upsert_nodes:
                nodes_by_id[node.id] = node

            remove_edges = set(args.remove_edge_ids)
            valid_node_ids = set(nodes_by_id.keys())
            edges_by_id = {
                e.id: e
                for e in graph.edges
                if e.id not in remove_edges and e.source in valid_node_ids and e.target in valid_node_ids
            }
            for edge in args.upsert_edges:
                if edge.source not in valid_node_ids or edge.target not in valid_node_ids:
                    raise ValueError(f"连线 {edge.id} 引用了不存在的节点：{edge.source} -> {edge.target}")
                edges_by_id[edge.id] = edge

            graph = VsmGraph(nodes=list(nodes_by_id.values()), edges=list(edges_by_id.values()))

        graph, annotated_count = _annotate_ai_estimate_source(graph)
        if args.auto_layout:
            graph = _auto_layout_graph(graph)

        if args.name is not None:
            alt.name = args.name
        if args.description is not None:
            alt.description = args.description
        if args.customer_demand_per_day is not None:
            alt.customer_demand_per_day = args.customer_demand_per_day
        if args.available_time_sec_per_day is not None:
            alt.available_time_sec_per_day = args.available_time_sec_per_day
        alt.graph_json = graph.model_dump_json()
        db.commit()
        db.refresh(alt)

        kpis = engine_calculate_vsm_kpis(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            shift_calendars=_project_cal_map(proj),
            products=[ProductOut.model_validate(p) for p in proj.products],
        )
        return {
            "alternative_id": alt.id,
            "name": alt.name,
            "is_main": alt.is_main,
            "node_count": len(graph.nodes),
            "edge_count": len(graph.edges),
            "annotated_estimate_nodes": annotated_count,
            "kpis": kpis.model_dump(mode="json"),
        }


def tool_calculate_vsm_kpis(args: CalculateVsmKpisIn) -> dict[str, Any]:
    init_db()
    if args.alternative_id:
        with get_session_factory()() as db:
            alt = _get_alt_or_raise(db, args.alternative_id)
            proj = _get_project_or_raise(db, alt.project_id)
            graph = args.graph or VsmGraph.model_validate(json.loads(alt.graph_json))
            demand = args.customer_demand_per_day or alt.customer_demand_per_day
            avail = args.available_time_sec_per_day or alt.available_time_sec_per_day
            kpis = engine_calculate_vsm_kpis(
                graph=graph,
                customer_demand_per_day=demand,
                available_time_sec_per_day=avail,
                shift_calendars=_project_cal_map(proj),
                products=[ProductOut.model_validate(p) for p in proj.products],
            )
            return {"alternative_id": alt.id, "kpis": kpis.model_dump(mode="json")}

    if args.graph is None:
        raise ValueError("必须提供 alternative_id 或 graph")
    if args.customer_demand_per_day is None or args.available_time_sec_per_day is None:
        raise ValueError("无状态预览计算必须提供 customer_demand_per_day 与 available_time_sec_per_day")
    kpis = engine_calculate_vsm_kpis(
        graph=args.graph,
        customer_demand_per_day=args.customer_demand_per_day,
        available_time_sec_per_day=args.available_time_sec_per_day,
    )
    return {"alternative_id": None, "kpis": kpis.model_dump(mode="json")}


def tool_list_alternative_nodes(args: ListAlternativeNodesIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'))
        upstream, downstream = _build_material_adjacency(graph)
        type_filter = set(args.node_types) if args.node_types else None
        items: list[dict[str, Any]] = []
        for node in graph.nodes:
            if type_filter is not None and node.type not in type_filter:
                continue
            data = node.data or {}
            items.append(
                {
                    "id": node.id,
                    "type": node.type,
                    "label": str(data.get("label") or node.id),
                    "data_source": str(data.get("dataSource") or "unset"),
                    "upstream_ids": upstream.get(node.id, []),
                    "downstream_ids": downstream.get(node.id, []),
                }
            )
        return {
            "alternative_id": alt.id,
            "alternative_name": alt.name,
            "total_nodes": len(graph.nodes),
            "matched_count": len(items),
            "nodes": items,
        }


def tool_get_node_detail(args: GetNodeDetailIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'))
        node_map = {n.id: n for n in graph.nodes}
        missing = [nid for nid in args.node_ids if nid not in node_map]
        if missing:
            raise ValueError(f"节点不存在：{', '.join(missing)}")

        upstream, downstream = _build_material_adjacency(graph)
        proc_metric_map: dict[str, dict[str, Any]] = {}
        warnings_by_node: dict[str, list[dict[str, Any]]] = defaultdict(list)
        if args.include_static_metric:
            kpis = engine_calculate_vsm_kpis(
                graph=graph,
                customer_demand_per_day=alt.customer_demand_per_day,
                available_time_sec_per_day=alt.available_time_sec_per_day,
                shift_calendars=_project_cal_map(proj),
                products=[ProductOut.model_validate(p) for p in proj.products],
            )
            proc_metric_map = {pm.node_id: pm.model_dump(mode="json") for pm in kpis.process_metrics}
            for w in kpis.warnings:
                if w.node_id:
                    warnings_by_node[w.node_id].append(w.model_dump(mode="json"))

        def _edge_brief(edge: VsmEdge, peer_key: Literal["source", "target"]) -> dict[str, Any]:
            edata = edge.data or {}
            return {
                "id": edge.id,
                peer_key: getattr(edge, peer_key),
                "flowKind": str(edata.get("flowKind") or "push"),
                "label": str(edata.get("label") or ""),
                "bomMultiplier": edata.get("bomMultiplier"),
                "transitDays": edata.get("transitDays"),
            }

        details: list[dict[str, Any]] = []
        for nid in args.node_ids:
            node = node_map[nid]
            item: dict[str, Any] = {
                "id": node.id,
                "type": node.type,
                "label": str((node.data or {}).get("label") or node.id),
                "position": node.position.model_dump(mode="json"),
                "data": node.data or {},
                "upstream_ids": upstream.get(node.id, []),
                "downstream_ids": downstream.get(node.id, []),
                "incoming_edges": [_edge_brief(e, "source") for e in graph.edges if e.target == node.id],
                "outgoing_edges": [_edge_brief(e, "target") for e in graph.edges if e.source == node.id],
            }
            if args.include_static_metric:
                item["static_metric"] = proc_metric_map.get(node.id)
                item["warnings"] = warnings_by_node.get(node.id, [])
            details.append(item)

        return {"alternative_id": alt.id, "count": len(details), "nodes": details}


def tool_run_discrete_simulation(args: RunDiscreteSimulationIn) -> dict[str, Any]:
    init_db()
    cfg = args.config
    if cfg.warmup_days >= cfg.sim_days:
        raise ValueError("预热天数（warmup_days）必须小于总仿真天数（sim_days）")

    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json))
        daily_sec_override = _resolve_daily_sec_override(db, proj.id, cfg.shift_calendar_id)
        products = [ProductOut.model_validate(p) for p in proj.products]
        cal_map = _project_cal_map(proj)
        result = engine_run_discrete_simulation(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            config=cfg,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=cal_map,
        )
        run_id: str | None = None
        if args.save_run:
            # 与 REST 仿真接口同口径：入库时一并保存输入快照与指纹，
            # 否则后续流动诊断无法核验「这次仿真对应哪一版输入」（审核 T1.9）。
            snapshot = ensure_input_snapshot(
                db,
                alt.id,
                graph=graph,
                customer_demand_per_day=alt.customer_demand_per_day,
                available_time_sec_per_day=alt.available_time_sec_per_day,
                config=cfg,
                products=products,
                shift_calendars=cal_map,
                daily_working_sec_override=daily_sec_override,
            )
            run = SimulationRun(
                alternative_id=alt.id,
                status="completed",
                config_json=cfg.model_dump_json(),
                result_json=result.model_dump_json(),
                fingerprint=build_sim_fingerprint(
                    graph=graph,
                    customer_demand_per_day=alt.customer_demand_per_day,
                    available_time_sec_per_day=alt.available_time_sec_per_day,
                    config=cfg,
                    products=products,
                    shift_calendars=cal_map,
                    daily_working_sec_override=daily_sec_override,
                ),
                snapshot_id=snapshot.id,
            )
            db.add(run)
            db.flush()
            _prune_old_simulation_runs(db, alt.id, keep=20)
            prune_orphan_snapshots(db, alt.id)
            db.commit()
            run_id = run.id

        result_dict = result.model_dump(mode="json")
        if not args.include_timeseries:
            wip_pts = len(result.wip_series)
            daily_pts = len(result.daily_series)
            result_dict.pop("wip_series", None)
            result_dict.pop("daily_series", None)
            result_dict["timeseries_omitted"] = True
            result_dict["wip_series_points"] = wip_pts
            result_dict["daily_series_points"] = daily_pts
            result_dict["timeseries_hint"] = (
                "已省略原始采样数组以精简上下文；如需查询断货、安全库存越限或日产出异常天数，"
                "请调用 diagnose_simulation_timeseries"
            )

        return {
            "alternative_id": alt.id,
            "run_id": run_id,
            "saved": args.save_run,
            "result": result_dict,
        }


def tool_query_simulation_summary(args: QuerySimulationSummaryIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        run, result = _load_simulation_run(db, alt.id, args.run_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'))
        node_map = {n.id: n for n in graph.nodes}
        upstream, downstream = _build_material_adjacency(graph)

        sort_key_map = {
            "utilization": lambda pm: pm.utilization_pct,
            "blocked": lambda pm: pm.blocked_pct,
            "starved": lambda pm: pm.starved_pct,
            "breakdown": lambda pm: pm.breakdown_pct,
            "changeover": lambda pm: pm.changeover_pct,
            "rework": lambda pm: pm.rework_units,
            "scrap": lambda pm: pm.scrap_units,
            "working": lambda pm: pm.working_pct,
            "foreign_working": lambda pm: pm.foreign_working_pct,
        }
        sorted_procs = sorted(result.process_metrics, key=sort_key_map[args.sort_processes_by], reverse=True)
        proc_ranking = [
            {
                "node_id": pm.node_id,
                "label": pm.label,
                "utilization_pct": pm.utilization_pct,
                "working_pct": pm.working_pct,
                "internal_working_pct": round(max(0.0, pm.working_pct - pm.foreign_working_pct), 2),
                "foreign_working_pct": pm.foreign_working_pct,
                "changeover_pct": pm.changeover_pct,
                "breakdown_pct": pm.breakdown_pct,
                "blocked_pct": pm.blocked_pct,
                "starved_pct": pm.starved_pct,
                "completed_units": pm.completed_units,
                "scrap_units": pm.scrap_units,
                "rework_units": pm.rework_units,
                "avg_cycle_sec": pm.avg_cycle_sec,
                "upstream_ids": upstream.get(pm.node_id, []),
                "downstream_ids": downstream.get(pm.node_id, []),
            }
            for pm in sorted_procs[: args.top_n]
        ]

        buffer_summary = []
        for bm in result.buffer_metrics:
            ndata = (node_map[bm.node_id].data or {}) if bm.node_id in node_map else {}
            buffer_summary.append(
                {
                    **bm.model_dump(mode="json"),
                    "safety_stock": _optional_float(ndata.get("safetyStock")),
                    "max_capacity": _optional_float(ndata.get("maxCapacity")),
                }
            )

        return {
            "alternative_id": alt.id,
            "run_id": run.id,
            "created_at": run.created_at.isoformat() if run.created_at else None,
            "config": json.loads(run.config_json or "{}"),
            "overview": {
                "avg_daily_throughput": result.avg_daily_throughput,
                "target_daily_demand": result.target_daily_demand,
                "customer_daily_shipments": result.customer_daily_shipments,
                "static_daily_capacity": result.static_daily_capacity,
                "bottleneck_daily_output": result.bottleneck_daily_output,
                "service_level_pct": result.service_level_pct,
                "on_time_delivery_pct": result.on_time_delivery_pct,
                "avg_lead_time_days": result.avg_lead_time_days,
                "p50_lead_time_days": result.p50_lead_time_days,
                "p95_lead_time_days": result.p95_lead_time_days,
                "static_lead_time_days": result.static_lead_time_days,
                "avg_wip_units": result.avg_wip_units,
                "max_wip_units": result.max_wip_units,
                "total_completed_units": result.total_completed_units,
                "total_scrap_units": result.total_scrap_units,
                "sim_bottleneck_node_id": result.sim_bottleneck_node_id,
                "sim_bottleneck_label": result.sim_bottleneck_label,
                "sim_bottleneck_util_pct": result.sim_bottleneck_util_pct,
                "warmup_days": result.warmup_days,
                "sim_days": result.sim_days,
                "replications": result.replications,
                "warmup_warning": result.warmup_warning,
                "formula_deviations": [d.model_dump(mode="json") for d in result.formula_deviations],
            },
            "metric_definitions": {
                "scrap_units_vs_rework_units": "scrap_units 为报废不可恢复件数；rework_units 为返工回流件数",
                "working_pct_vs_foreign_working_pct": "working_pct 含外部共享订单在内；本线加工为 internal_working_pct",
                "capacity_vs_throughput": "static_daily_capacity 为按当前需求结构的可交付量（静态口径，封顶于需求）；avg_daily_throughput 为仿真工序产出（不受需求封顶）；customer_daily_shipments 为客户实发量",
            },
            "sorted_by": args.sort_processes_by,
            "process_loss_ranking": proc_ranking,
            "buffer_summary": buffer_summary,
            "product_metrics": [p.model_dump(mode="json") for p in result.product_metrics],
            "timeseries_available": {
                "wip_series_points": len(result.wip_series),
                "daily_series_points": len(result.daily_series),
            },
        }


def tool_diagnose_simulation_timeseries(args: DiagnoseSimulationTimeseriesIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        run, result = _load_simulation_run(db, alt.id, args.run_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'))
        node_map = {n.id: n for n in graph.nodes}
        upstream, downstream = _build_material_adjacency(graph)
        filter_ids = set(args.node_ids) if args.node_ids else None

        out: dict[str, Any] = {
            "alternative_id": alt.id,
            "run_id": run.id,
            "scope": args.scope,
            "exclude_warmup": args.exclude_warmup,
            "warmup_days": result.warmup_days,
            "sim_days": result.sim_days,
        }

        if args.scope in {"all", "buffer_alerts"}:
            filtered_wip_pts = [
                (idx, pt)
                for idx, pt in enumerate(result.wip_series)
                if not args.exclude_warmup or pt.day >= result.warmup_days - 1e-9
            ]
            buffer_alerts: list[dict[str, Any]] = []
            for bm in result.buffer_metrics:
                if filter_ids is not None and bm.node_id not in filter_ids:
                    continue
                ndata = (node_map[bm.node_id].data or {}) if bm.node_id in node_map else {}
                safety_stock = _optional_float(ndata.get("safetyStock"))
                max_cap = _optional_float(ndata.get("maxCapacity"))
                if max_cap is not None and max_cap <= 0:
                    max_cap = None

                samples: list[tuple[int, float, float]] = [
                    (idx, pt.day, float(pt.buffers[bm.node_id]))
                    for idx, pt in filtered_wip_pts
                    if bm.node_id in pt.buffers
                ]
                zero_hits = [(idx, d, v) for idx, d, v in samples if v <= 1e-6]
                safety_hits = (
                    [(idx, d, v) for idx, d, v in samples if v < safety_stock]
                    if safety_stock is not None and safety_stock > 0
                    else []
                )
                cap_hits = (
                    [(idx, d, v) for idx, d, v in samples if v >= max_cap - 1e-6]
                    if max_cap is not None
                    else []
                )

                vals = [v for _, _, v in samples]
                buffer_alerts.append(
                    {
                        "node_id": bm.node_id,
                        "label": bm.label,
                        "node_type": bm.node_type,
                        "sampled_points": len(samples),
                        "safety_stock": safety_stock if safety_stock and safety_stock > 0 else None,
                        "max_capacity": max_cap,
                        "min_wip": round(min(vals), 2) if vals else None,
                        "max_wip": round(max(vals), 2) if vals else bm.max_wip,
                        "avg_wip_sampled": round(sum(vals) / len(vals), 2) if vals else bm.avg_wip,
                        "end_wip": bm.end_wip,
                        "kanban_triggers": bm.kanban_triggers,
                        "zero_stock_count": len(zero_hits),
                        "zero_stock_intervals": _build_sample_intervals(zero_hits),
                        "below_safety_stock_count": len(safety_hits) if safety_stock and safety_stock > 0 else None,
                        "below_safety_stock_intervals": _build_sample_intervals(safety_hits)
                        if safety_stock and safety_stock > 0
                        else [],
                        "at_capacity_count": len(cap_hits) if max_cap is not None else None,
                        "at_capacity_intervals": _build_sample_intervals(cap_hits) if max_cap is not None else [],
                        "upstream_ids": upstream.get(bm.node_id, []),
                        "downstream_ids": downstream.get(bm.node_id, []),
                    }
                )
            out["buffer_alerts"] = buffer_alerts

        if args.scope in {"all", "daily_anomalies"}:
            warmup_day_cutoff = int(result.warmup_days) if args.exclude_warmup else 0
            eval_days = [d for d in result.daily_series if d.day > warmup_day_cutoff]
            threshold_units = round(result.target_daily_demand * (args.output_threshold_pct / 100.0), 2)
            stockout_days = [d.model_dump(mode="json") for d in eval_days if d.stockout_units > 0]
            below_threshold = [d.model_dump(mode="json") for d in eval_days if d.output_units < threshold_units]
            worst = sorted(eval_days, key=lambda d: (-d.stockout_units, d.output_units, d.day))[: args.top_worst_days]
            out["daily_anomalies"] = {
                "evaluated_days": len(eval_days),
                "target_daily_demand": result.target_daily_demand,
                "output_threshold_pct": args.output_threshold_pct,
                "output_threshold_units": threshold_units,
                "total_stockout_units": round(sum(d.stockout_units for d in eval_days), 2),
                "stockout_days_count": len(stockout_days),
                "stockout_days": stockout_days,
                "below_threshold_days_count": len(below_threshold),
                "below_threshold_days": below_threshold,
                "worst_days": [d.model_dump(mode="json") for d in worst],
            }

        return out


def tool_diagnose_flow_physics(args: DiagnoseFlowPhysicsIn) -> dict[str, Any]:
    """工厂物理学流动诊断（V1.2）：统一计量边界下的吞吐 / 在制品 / 流动时间、静态理论基准、三基准曲线与工序波动排队估算。"""
    init_db()
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        try:
            diag = build_flow_diagnostics_for_alternative(
                db,
                alt,
                shift_calendars=_project_cal_map(proj),
                boundary=args.boundary,
                simulation_run_id=args.simulation_run_id,
                subrange_start_id=args.subrange_start_id,
                subrange_end_id=args.subrange_end_id,
                force_curves=args.force_curves,
            )
        except LookupError as exc:
            raise ValueError(
                f"仿真记录不可用于流动诊断（方案 {alt.id}，simulation_run_id={args.simulation_run_id}）：{exc}"
            ) from exc
        payload = diag.model_dump(mode="json")
        if not args.include_curves:
            payload["curves"] = []
        if not args.include_all_processes:
            payload["process_variability"] = payload.get("process_variability", [])[:5]
        return {
            "alternative_id": alt.id,
            **payload,
            "metric_definitions": {
                "th_per_day": "合格品吞吐量（件/天；静态口径下取需求与瓶颈有效产能上限中较小者）",
                "wip_units": "平均在制品 = 缓冲排队 + 在机件（成品等价件；BOM 独立子段按该子段实际零件单位）",
                "ct_days": "合格品平均流动时间（天）；无有效样本时为空，不得用全部离界件兜底",
                "ct_p95_days": "合格品 P95 流动时间（天）；无有效样本时为空（平均值不可用于推断分位数）",
                "rb_per_day": "瓶颈有效产能上限（单品种取边界内网络最大流，多品种取固定配比满载上限）",
                "t0_eff_days": "原始流程时间（有效口径，含可用率、良率与换型摊销）",
                "w0_units": "理想临界在制品 = 瓶颈有效产能上限 × 原始流程时间",
                "flow_balance": "流量守恒：期末在制品 = 期初在制品 + 流入 − 合格流出 − 报废流出",
                "outflow_per_day": "全部离界速率 = 合格吞吐 + 报废流出（利特尔检验采用）",
                "avg_ct_good_days": "合格离界件平均流动时间（天），样本量见 ct_sample_good_count",
                "avg_ct_scrap_days": "报废离界件平均流动时间（天），样本量见 ct_sample_scrap_count",
                "avg_ct_all_days": "全部离界件平均流动时间（天），样本量见 ct_sample_all_count",
                "evidence_quality": (
                    "流动时间样本证据质量：sufficient（覆盖率≥90%）/ limited（覆盖率不足，仅供参考）/ none（无样本）"
                ),
                "conclusion_reliable": (
                    "结论是否可信：覆盖率不足且无在制品漂移直接证据时为 false，状态为 insufficient_evidence，不给出稳态结论"
                ),
                "effective_available_time_sec_per_day": (
                    "本次诊断实际使用的每日有效工作时间（秒）：该次仿真实际采用的有效工时（结果字段 daily_working_sec）"
                    " > 输入快照记录的班次覆盖工时 > 画布可用工时；r_b、T0 与吞吐 / 流动时间换算统一使用该值"
                ),
                "legacy_result_scope": (
                    "core.in_process_basis 为 legacy 时结果只作历史展示：benchmark_at_current_wip 为空，"
                    "且不参与瓶颈、过量投料、阻塞与饥饿等动态诊断"
                ),
                "boundary_demand_per_day": (
                    "折算到本边界计量单位后的需求；BOM 独立子段按零件单位计量时与客户成品需求不同"
                ),
                "static_basis": (
                    "静态基准的输入来源：snapshot（该次仿真的输入快照）/ fingerprint_matched（指纹一致）/ "
                    "current_unverified（无快照且无法核验，此时不使用历史仿真运行点，禁止跨版本混算）/ current"
                ),
                "curves": (
                    "三基准曲线采样点：wip 为横轴在制品，th_* 为吞吐（件/天），ct_*_days 为流动时间（天）；"
                    "仅在 r_b > 0、T0 > 0、非 legacy 且拓扑适用时给出；"
                    "受限拓扑下须显式传 force_curves=true 才会给出，否则为空数组；"
                    "include_curves=false 时不携带曲线"
                ),
                "applicability.forced_extrapolation / forced_warning": (
                    "受限拓扑下 force_curves=true 实际输出外推曲线时为 true，并给出专门警告："
                    "该曲线为显式强制外推输出，仅供专家复核，不得直接用于现场投料或产能决策"
                ),
                "process_variability": (
                    "逐工序波动与排队估算：cv0 为净加工波动（来源 cv0_source：stopwatch_samples 现场秒表样本 / "
                    "node_config 节点手工指定 / global_default 仿真配置或默认 0.10）；cv_e 为含故障与换型的有效加工波动，"
                    "cv_e_breakdown 为方差三项（cv0_sq / breakdown_sq / changeover_sq）；cv_a 为到达波动"
                    "（cv_a_source：simulation 仿真实测 / static_linking 上游 CV_d 传递 / static_first_process 首工序默认）；"
                    "estimated_queue_sec 为多机台 VUT 稳态近似排队时长，queue_unstable=true（利用率 ≥ 99%）时不给出；"
                    "sim_cv_a / sim_cv_e / sim_cv_d 为 DES 实测值，样本不足 5 条或旧口径结果为 null；"
                    "按批到货时按件 sim_cv_a 会被批内零间隔放大：sim_cv_a_batch 为按批次到达波动"
                    "（同一时刻到达的件归为一批）、sim_batch_size_mean 为平均批大小，排队估算仍按按件口径"
                ),
                "utilization_sensitivity": (
                    "主放大工序（排队估算最重者）的「利用率–排队时长」敏感度曲线，整条曲线属同一工序（node_id / label）"
                ),
            },
        }


def tool_run_wip_sweep_experiment(args: RunWipSweepExperimentIn) -> dict[str, Any]:
    """对一组 WIP 上限逐点运行多复制 DES（CONWIP 通行卡门控），给出扫描明细与达标推荐区间。

    与 Web 端异步作业同一引擎；本工具同步执行、结果不落库（不写仿真历史与输入快照）。
    """
    init_db()
    cfg = args.sim_config
    validate_wip_sweep_sim_config(cfg)
    validate_wip_sweep_backorder_target(cfg, args.target_final_delivery_rate_pct, args.backorder_grace_days)

    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json))
        daily_sec_override = _resolve_daily_sec_override(db, proj.id, cfg.shift_calendar_id)
        products = [ProductOut.model_validate(p) for p in proj.products]
        cal_map = _project_cal_map(proj)
        result = run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            config=cfg,
            products=products,
            shift_calendars=cal_map,
            daily_working_sec_override=daily_sec_override,
            target_service_level_pct=args.target_service_level_pct,
            target_otd_pct=args.target_otd_pct,
            target_final_delivery_rate_pct=args.target_final_delivery_rate_pct,
            backorder_grace_days=args.backorder_grace_days,
            min_backorder_clear_rate_pct=args.min_backorder_clear_rate_pct,
            wip_points=args.wip_points,
        )
        return {
            "alternative_id": alt.id,
            **result.model_dump(mode="json"),
            "saved": False,
            "hint": (
                "扫描结果不写入仿真历史与输入快照；需要进度、取消或一键建方案时，"
                "请用 Web 端「WIP 控投实验」面板或 REST 异步作业"
            ),
            "metric_definitions": {
                "wip_cap": "该扫描点的 CONWIP 通行卡上限（制造边界内在制品，边界计量单位）",
                "avg_wip_observed": "制造边界时间平均在制品（与 W_0 同口径）；图表横轴取该值而非 wip_cap",
                "th_mean / th_ci95": "各复制合格品日均吞吐的均值与 95% 置信区间半宽（件/天）",
                "ct_mean_days / ct_ci95_days / ct_p95_days": (
                    "流动时间均值、95% 置信区间半宽与 P95（天）；样本来源见 ct_sample_scope："
                    "good_only = 合格离界样本；all_exits_fallback = 无合格样本时回退全部离界样本（含报废件，"
                    "不得当作客户产品流动时间）；none = 无观测样本或停滞"
                ),
                "ct_sample_scope": (
                    "流动时间观测样本来源：good_only / all_exits_fallback（含报废件回退）/ none"
                ),
                "meets_targets / reject_reason": (
                    "后端统一达标结论与未通过原因（与推荐区间筛选严格同源，按未舍入原值比较）；"
                    "展示百分数因四舍五入看似达标而原值不足时，reject_reason 带出 3 位小数原始率与分子 / 分母"
                ),
                "service_level_pct": "即时满足率（欠交补交不计入）；需要含补交口径时看 final_delivery_rate_pct",
                "final_delivery_rate_pct": "最终交付率（含欠交补交）",
                "final_delivery_rate_cohort_pct": (
                    "补交口径达成率（宽限期队列）：只统计发生时刻 ≤ 统计期末 − backorder_grace_days 的需求事件，"
                    "队列内期末未清欠交计入未达成；宽限期为 0 时与 final_delivery_rate_pct 同值"
                ),
                "backorder_created_units / backorder_fulfilled_units / backorder_end_units": (
                    "期内欠交发生 / 补交完成 / 期末未清件数（各复制均值）；"
                    "backorder_clear_rate_pct = 补交完成 ÷ 欠交发生（无欠交时记 100%）"
                ),
                "backorder_incomplete": (
                    "欠交未清：启用补交口径目标且欠交完成率低于 min_backorder_clear_rate_pct；"
                    "不计入推荐区间，也不作为推荐上界的下一档"
                ),
                "stalled": "停滞点：统计期内制造边界既无进入也无合格离界；不计入推荐区间，不得当作有效产能",
                "recommendation": (
                    "wip_cap_low 为满足目标的最小上限；wip_cap_high 在向上取整的裕度内（不超过 low 的 20% 缓冲）"
                    "取连续达标的最大实测上限，不越出已测范围；实测吞吐低于目标所需供给且伴随成品库存净消耗的点"
                    "（吃老本）不计入推荐区间；target_achievable=false 时 low/high 均为 null，只给 reason"
                ),
                "bottleneck_shifts": "上限变化导致瓶颈节点改变时的逐条摘要",
            },
        }


def tool_compare_alternatives(args: CompareAlternativesIn) -> dict[str, Any]:
    init_db()
    with get_session_factory()() as db:
        proj = _get_project_or_raise(db, args.project_id)
        alts = list(proj.alternatives)
        if args.alternative_ids:
            id_set = set(args.alternative_ids)
            alts = [a for a in alts if a.id in id_set]
        if not alts:
            raise ValueError("未匹配到可供对比的方案")

        cal_map = _project_cal_map(proj)
        products = [ProductOut.model_validate(p) for p in proj.products]
        static_cmp = run_compare_alternatives(
            project_id=proj.id,
            alternatives=alts,
            baseline_id=args.baseline_id,
            shift_calendars=cal_map,
            products=products,
        )
        out: dict[str, Any] = {"static_compare": static_cmp.model_dump(mode="json")}

        if args.include_simulation:
            cfg = args.sim_config
            if cfg.warmup_days >= cfg.sim_days:
                cfg = cfg.model_copy(update={"warmup_days": max(0.0, cfg.sim_days * 0.2)})
            daily_sec_override = _resolve_daily_sec_override(db, proj.id, cfg.shift_calendar_id)
            sim_map: dict[str, tuple[SimulationResultOut, bool]] = {}
            for alt in alts:
                graph = VsmGraph.model_validate(json.loads(alt.graph_json))
                fingerprint = build_sim_fingerprint(
                    graph=graph,
                    customer_demand_per_day=alt.customer_demand_per_day,
                    available_time_sec_per_day=alt.available_time_sec_per_day,
                    config=cfg,
                    products=products,
                    shift_calendars=cal_map,
                    daily_working_sec_override=daily_sec_override,
                )
                if args.use_latest_saved_sim:
                    cached = find_reusable_run(db, alt.id, fingerprint)
                    if cached is not None:
                        sim_map[alt.id] = (SimulationResultOut.model_validate(json.loads(cached.result_json)), True)
                        continue
                res = engine_run_discrete_simulation(
                    graph=graph,
                    customer_demand_per_day=alt.customer_demand_per_day,
                    available_time_sec_per_day=alt.available_time_sec_per_day,
                    config=cfg,
                    products=products,
                    daily_working_sec_override=daily_sec_override,
                    shift_calendars=cal_map,
                )
                run = SimulationRun(
                    alternative_id=alt.id,
                    status="completed",
                    config_json=cfg.model_dump_json(),
                    result_json=res.model_dump_json(),
                    fingerprint=fingerprint,
                )
                db.add(run)
                db.flush()
                _prune_old_simulation_runs(db, alt.id, keep=20)
                sim_map[alt.id] = (res, False)
            db.commit()
            sim_cmp = run_compare_simulations(
                project_id=proj.id,
                alternatives=alts,
                sim_map=sim_map,
                baseline_id=args.baseline_id,
            )
            out["simulation_compare"] = sim_cmp.model_dump(mode="json")

        return out


def tool_run_resilience_analysis(args: RunResilienceAnalysisIn) -> dict[str, Any]:
    init_db()
    if args.warmup_days >= args.sim_days:
        raise ValueError("预热天数（warmup_days）必须小于总仿真天数（sim_days）")

    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json))
        validate_disruption_target(graph, args.disruption)
        daily_sec_override = _resolve_daily_sec_override(db, proj.id, args.shift_calendar_id)
        products = [ProductOut.model_validate(p) for p in proj.products]
        cal_map = _project_cal_map(proj)

        req = ResilienceRequest(
            name=args.name,
            disruption=args.disruption,
            sim_days=args.sim_days,
            warmup_days=args.warmup_days,
            replications=args.replications,
            base_seed=args.base_seed,
            shift_calendar_id=args.shift_calendar_id,
            ct_cv=args.ct_cv,
            mttr_min=args.mttr_min,
            enable_breakdowns=args.enable_breakdowns,
            enable_rework=args.enable_rework,
            enable_backorder=args.enable_backorder,
        )
        res = engine_run_resilience(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            request=req,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=cal_map,
        )

        scenario_id: str | None = None
        if args.save_scenario:
            sc = ResilienceScenario(
                alternative_id=alt.id,
                name=args.name,
                disruption_type=args.disruption.disruption_type,
                target_node_id=args.disruption.target_node_id,
                duration_hours=args.disruption.duration_days * 24.0,
                severity=args.disruption.severity,
                result_json=json.dumps(
                    {"start_day": args.disruption.start_day, "result": res.model_dump()},
                    ensure_ascii=False,
                ),
                request_json=req.model_dump_json(),
            )
            db.add(sc)
            db.commit()
            scenario_id = sc.id

        out: dict[str, Any] = {
            "alternative_id": alt.id,
            "scenario_id": scenario_id,
            "saved": args.save_scenario,
            "result": res.model_dump(mode="json"),
        }
        if args.compare_strategies:
            cmp_req = ResilienceCompareRequest(
                disruption=args.disruption,
                sim_days=args.sim_days,
                warmup_days=args.warmup_days,
                replications=args.replications,
                base_seed=args.base_seed,
                shift_calendar_id=args.shift_calendar_id,
                ct_cv=args.ct_cv,
                mttr_min=args.mttr_min,
                enable_breakdowns=args.enable_breakdowns,
                enable_rework=args.enable_rework,
                enable_backorder=args.enable_backorder,
            )
            cmp_res = compare_resilience_strategies(
                alternative_id=alt.id,
                graph=graph,
                customer_demand_per_day=alt.customer_demand_per_day,
                available_time_sec_per_day=alt.available_time_sec_per_day,
                request=cmp_req,
                products=products,
                daily_working_sec_override=daily_sec_override,
                shift_calendars=cal_map,
            )
            out["strategy_comparison"] = cmp_res.model_dump(mode="json")

        return out


def tool_export_alternative_artifact(args: ExportAlternativeArtifactIn) -> dict[str, Any]:
    init_db()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    with get_session_factory()() as db:
        alt = _get_alt_or_raise(db, args.alternative_id)
        proj = _get_project_or_raise(db, alt.project_id)
        graph = VsmGraph.model_validate(json.loads(alt.graph_json))

        if args.format == "json":
            filename = _sanitize_export_filename(args.filename or "", alt.name, ".vsm.json")
            target = (OUTPUT_DIR / filename).resolve()
            if not target.is_relative_to(OUTPUT_DIR.resolve()):
                raise ValueError("导出路径必须位于项目 output/ 目录内")
            payload = {
                "name": alt.name,
                "description": alt.description,
                "customer_demand_per_day": alt.customer_demand_per_day,
                "available_time_sec_per_day": alt.available_time_sec_per_day,
                "graph": json.loads(alt.graph_json),
            }
            content = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        else:
            filename = _sanitize_export_filename(args.filename or "", alt.name, ".xlsx")
            target = (OUTPUT_DIR / filename).resolve()
            if not target.is_relative_to(OUTPUT_DIR.resolve()):
                raise ValueError("导出路径必须位于项目 output/ 目录内")
            kpis = engine_calculate_vsm_kpis(
                graph=graph,
                customer_demand_per_day=alt.customer_demand_per_day,
                available_time_sec_per_day=alt.available_time_sec_per_day,
                shift_calendars=_project_cal_map(proj),
                products=[ProductOut.model_validate(p) for p in proj.products],
            )
            content = export_alternative_to_xlsx(alt.name, graph, kpis)

        target.write_bytes(content)
        return {
            "alternative_id": alt.id,
            "format": args.format,
            "file_path": str(target),
            "size_bytes": len(content),
        }


# ---------- 工具注册表与 JSON-RPC 2.0 调度 ----------

ToolSpec = tuple[str, type[BaseModel], Callable[[Any], dict[str, Any]]]

TOOL_REGISTRY: dict[str, ToolSpec] = {
    "list_projects": (
        "列出本地 CHAGE and ASKA 数据库中的全部价值流项目、产品族、班次日历与方案摘要（含项目 ID 与方案 ID）。",
        ListProjectsIn,
        tool_list_projects,
    ),
    "get_alternative": (
        "读取指定方案的完整图谱（nodes/edges）、所属项目产品与班次信息，并可同步返回静态 KPI 与结构告警。大型产线建议先用 list_alternative_nodes + get_node_detail 渐进查看。",
        GetAlternativeIn,
        tool_get_alternative,
    ),
    "list_alternative_nodes": (
        "轻量列出指定方案中全部或指定类型的节点摘要（id/type/label/data_source/上下游 ID），不返回详细属性 JSON，避免大画布上下文膨胀。",
        ListAlternativeNodesIn,
        tool_list_alternative_nodes,
    ),
    "get_node_detail": (
        "按节点 ID 列表精确获取 1–10 个节点的完整属性、直连入边/出边及对应静态 KPI 指标与告警，适合渐进式核查特定工序或库存。",
        GetNodeDetailIn,
        tool_get_node_detail,
    ),
    "create_vsm_project": (
        "新建 VSM 项目与主基线方案；支持 Kahn 拓扑自动排布缺失坐标、自动补标 AI 默认估算数据来源，并立即可返静态 KPI。",
        CreateVsmProjectIn,
        tool_create_vsm_project,
    ),
    "clone_alternative": (
        "从既有方案复制派生新的改善候选方案（is_main=False），用于在不破坏主基线的前提下试验精益改善举措。",
        CloneAlternativeIn,
        tool_clone_alternative,
    ),
    "patch_alternative_graph": (
        "对指定方案图谱执行节点/连线增删改、需求与有效工时调整或整图替换；默认拦截对主基线（is_main=True）的直接覆盖，修改后立即重算并返回完整 KPI 与告警。",
        PatchAlternativeGraphIn,
        tool_patch_alternative_graph,
    ),
    "calculate_vsm_kpis": (
        "调用后端静态 KPI 引擎计算节拍、总前置期 PLT、增值比 VA%、工序负荷与山积图数据、公式偏差提示及结构校验告警。",
        CalculateVsmKpisIn,
        tool_calculate_vsm_kpis,
    ),
    "run_discrete_simulation": (
        "运行基于事件队列的离散事件仿真（含波动 CV、停机 MTTR、返修、多产品与班次日历）。默认仅返回汇总指标与提示（完整时序写入数据库供 diagnose_simulation_timeseries 按需诊断），避免原始数组撑爆上下文。",
        RunDiscreteSimulationIn,
        tool_run_discrete_simulation,
    ),
    "query_simulation_summary": (
        "读取指定或最新一次已保存的仿真结果摘要，无需重跑仿真；支持按综合利用率/阻塞/饥饿/故障/换型/返工/报废排序筛选工序 Top-N，并明确区分报废 vs 返工、本线加工 vs 外部订单占用及静态产能 vs 仿真产出。",
        QuerySimulationSummaryIn,
        tool_query_simulation_summary,
    ),
    "diagnose_simulation_timeseries": (
        "以纯 Python 对已保存仿真结果中的缓冲水位时序（wip_series）与逐日产出/缺货时序（daily_series）做确定性统计，精确返回各缓冲断货区间、跌破 safetyStock 区间、触及 maxCapacity 上限区间，以及低产与缺货最差天数，零算术误差且不输出冗长原始点位。",
        DiagnoseSimulationTimeseriesIn,
        tool_diagnose_simulation_timeseries,
    ),
    "compare_alternatives": (
        "对比项目下多方案的静态 KPI（前置期/WIP/瓶颈/产能改善幅度），并可选对比离散仿真实际产出与服务水平。",
        CompareAlternativesIn,
        tool_compare_alternatives,
    ),
    "diagnose_flow_physics": (
        "按统一计量边界（制造 / 交付 / 自定义区间）输出流动诊断：实际吞吐量、平均在制品（缓冲排队 + 在机件）、平均流动时间、瓶颈有效产能上限、原始流程时间、理想临界在制品、利特尔法则自检、适用性门禁与自动诊断卡片。默认读取最新一次已保存仿真；无仿真记录时按静态口径估算。",
        DiagnoseFlowPhysicsIn,
        tool_diagnose_flow_physics,
    ),
    "run_wip_sweep_experiment": (
        "对一组 WIP 上限逐点运行多复制离散仿真（每个扫描点按 CONWIP 通行卡门控制造边界内在制品），输出吞吐、流动时间与交付达成率的实测值和 95% 置信区间，识别瓶颈迁移、标记停滞点并给出达标推荐区间。同步执行、结果不落库；需要进度、取消或一键建方案时用 Web 端「WIP 控投实验」面板。",
        RunWipSweepExperimentIn,
        tool_run_wip_sweep_experiment,
    ),
    "run_resilience_analysis": (
        "注入供应商断供、设备故障、需求激增或物流延误扰动，评估生存时间 TTS、恢复时间 TTR、韧性评分与四类缓解对策效果。",
        RunResilienceAnalysisIn,
        tool_run_resilience_analysis,
    ),
    "export_alternative_artifact": (
        "将指定方案导出为规范的 .vsm.json 或多 Sheet .xlsx 分析报告，文件统一写入项目 output/ 目录并返回绝对路径。",
        ExportAlternativeArtifactIn,
        tool_export_alternative_artifact,
    ),
}


def _jsonrpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_rpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """处理单条 MCP JSON-RPC 2.0 消息；通知类消息返回 None。"""
    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}

    if method and str(method).startswith("notifications/"):
        return None
    if req_id is None and method in {"initialized", "cancelled"}:
        return None

    if method == "initialize":
        client_ver = str(params.get("protocolVersion") or MCP_PROTOCOL_DEFAULT)
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": client_ver,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": SERVER_INFO,
            },
        )

    if method == "ping":
        return _jsonrpc_ok(req_id, {})

    if method == "tools/list":
        tools_payload = [
            {
                "name": name,
                "description": desc,
                "inputSchema": model_cls.model_json_schema(),
            }
            for name, (desc, model_cls, _) in TOOL_REGISTRY.items()
        ]
        return _jsonrpc_ok(req_id, {"tools": tools_payload})

    if method == "tools/call":
        tool_name = params.get("name")
        raw_args = params.get("arguments") or {}
        if tool_name not in TOOL_REGISTRY:
            return _jsonrpc_error(req_id, -32601, f"未知工具：{tool_name}")
        _, model_cls, handler = TOOL_REGISTRY[tool_name]
        try:
            parsed = model_cls.model_validate(raw_args)
            result_data = handler(parsed)
            return _jsonrpc_ok(
                req_id,
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result_data, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                },
            )
        except ValidationError as exc:
            return _jsonrpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": f"参数校验失败：{exc}"}],
                    "isError": True,
                },
            )
        except Exception as exc:
            return _jsonrpc_ok(
                req_id,
                {
                    "content": [{"type": "text", "text": f"工具执行失败：{exc}"}],
                    "isError": True,
                },
            )

    if req_id is None:
        return None
    return _jsonrpc_error(req_id, -32601, f"不支持的 MCP 方法：{method}")


def main() -> None:
    """启动 stdio JSON-RPC 2.0 循环；Windows 下显式启用 UTF-8 与行缓冲。"""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

    # 预先初始化数据库结构（含 WAL 与 busy_timeout）
    os.environ.setdefault("PYTHONUTF8", "1")
    init_db()
    _log("CHAGE and ASKA MCP server ready on stdio")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = _jsonrpc_error(None, -32700, f"JSON 解析失败：{exc}")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        if not isinstance(msg, dict):
            resp = _jsonrpc_error(None, -32600, "无效的 JSON-RPC 请求对象")
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_rpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
