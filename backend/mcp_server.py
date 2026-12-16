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

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.comparison import compare_alternatives as run_compare_alternatives
from backend.comparison import compare_simulations as run_compare_simulations
from backend.config import OUTPUT_DIR
from backend.db import get_session_factory, init_db
from backend.excel_io import export_alternative_to_xlsx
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
from backend.resilience_engine import compare_resilience_strategies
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
)
from backend.seed import ensure_default_shift_calendars
from backend.sim_engine import run_discrete_simulation as engine_run_discrete_simulation

MCP_PROTOCOL_DEFAULT = "2024-11-05"
SERVER_INFO = {"name": "vsmtool", "version": "0.1.0"}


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


class RunDiscreteSimulationIn(BaseModel):
    alternative_id: str = Field(min_length=1, description="目标方案 ID")
    config: SimulationConfigIn = Field(default_factory=SimulationConfigIn, description="离散仿真参数配置")
    save_run: bool = Field(default=True, description="是否将仿真结果持久化到项目历史（供 Web 端与后续对比复用）")


class CompareAlternativesIn(BaseModel):
    project_id: str = Field(min_length=1, description="项目 ID")
    alternative_ids: list[str] | None = Field(default=None, description="可选：参与对比的方案 ID 子集，默认对比全部方案")
    baseline_id: str | None = Field(default=None, description="可选：参照基线方案 ID，默认为主基线 is_main=True")
    include_simulation: bool = Field(default=False, description="是否同时执行/读取各方案离散仿真指标对比")
    use_latest_saved_sim: bool = Field(default=True, description="include_simulation=True 时优先复用最新已存仿真结果")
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
    compare_strategies: bool = Field(default=False, description="是否同时横向对比四类默认抗风险缓解对策")
    save_scenario: bool = Field(default=True, description="是否将单情景韧性结果持久化到数据库")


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
        result = engine_run_discrete_simulation(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            config=cfg,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=_project_cal_map(proj),
        )
        run_id: str | None = None
        if args.save_run:
            run = SimulationRun(
                alternative_id=alt.id,
                status="completed",
                config_json=cfg.model_dump_json(),
                result_json=result.model_dump_json(),
            )
            db.add(run)
            db.flush()
            _prune_old_simulation_runs(db, alt.id, keep=20)
            db.commit()
            run_id = run.id
        return {
            "alternative_id": alt.id,
            "run_id": run_id,
            "saved": args.save_run,
            "result": result.model_dump(mode="json"),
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
                if args.use_latest_saved_sim:
                    latest = db.scalar(
                        select(SimulationRun)
                        .where(SimulationRun.alternative_id == alt.id)
                        .order_by(SimulationRun.created_at.desc())
                        .limit(1)
                    )
                    if latest is not None:
                        sim_map[alt.id] = (SimulationResultOut.model_validate(json.loads(latest.result_json)), True)
                        continue
                graph = VsmGraph.model_validate(json.loads(alt.graph_json))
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
        "列出本地 VSMTool 数据库中的全部价值流项目、产品族、班次日历与方案摘要（含项目 ID 与方案 ID）。",
        ListProjectsIn,
        tool_list_projects,
    ),
    "get_alternative": (
        "读取指定方案的完整图谱（nodes/edges）、所属项目产品与班次信息，并可同步返回静态 KPI 与结构告警。",
        GetAlternativeIn,
        tool_get_alternative,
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
        "运行基于 SimPy 事件队列的离散事件仿真（含波动 CV、停机 MTTR、返修、多产品与班次日历），返回吞吐量、服务水平、P50/P95 前置期与瓶颈阻塞率。",
        RunDiscreteSimulationIn,
        tool_run_discrete_simulation,
    ),
    "compare_alternatives": (
        "对比项目下多方案的静态 KPI（前置期/WIP/瓶颈/产能改善幅度），并可选对比离散仿真实际产出与服务水平。",
        CompareAlternativesIn,
        tool_compare_alternatives,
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
    _log("VSMTool MCP server ready on stdio")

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
