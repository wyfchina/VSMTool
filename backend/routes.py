"""VSMTool REST API 路由定义。"""

from __future__ import annotations

import base64
import json
import math
import mimetypes
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from backend.comparison import compare_alternatives, compare_simulations
from backend.config import get_evidence_root
from backend.db import get_db, get_session_factory
from backend.excel_io import export_alternative_to_xlsx, import_xlsx_into_graph
from backend.factory_physics import (
    manufacturing_boundary_buffer_ids,
    run_wip_sweep_experiment,
)
from backend.field_capture import (
    build_skeleton_graph,
    build_verification_checklist,
    export_verification_xlsx,
    parse_field_capture_bytes,
)
from backend.flow_diagnostics_service import (
    build_flow_diagnostics_for_alternative,
    load_stored_sim_result,
)
from backend.input_snapshot import (
    build_input_payload,
    canonical_json,
    compute_input_hashes,
    ensure_input_snapshot,
    graph_hash_from_raw,
    prune_orphan_snapshots,
    snapshot_inputs,
)
from backend.kpi_engine import _split_product_tokens, calculate_vsm_kpis
from backend.models import (
    Alternative,
    FieldEvidence,
    InformationFlowModel,
    InputSnapshot,
    Product,
    Project,
    ResilienceScenario,
    ShiftCalendar,
    SimulationRun,
    _utcnow,
)
from backend.resilience_engine import (
    compare_resilience_strategies,
    run_resilience_analysis,
    validate_disruption_target,
    validate_resilience_request,
)
from backend.schemas import (
    AlternativeCloneRequest,
    AlternativeCreate,
    AlternativeOut,
    AlternativeSummaryOut,
    AlternativeUpdate,
    CompareRequest,
    CompareResponse,
    DisruptionSpec,
    FieldEvidenceOut,
    FieldImportResponse,
    FlowDiagnosticsOut,
    FlowDiagnosticsRequest,
    InputSnapshotBrief,
    InputSnapshotOut,
    KpiCalculateRequest,
    ProductCreate,
    ProductOut,
    ProductUpdate,
    ProjectCreate,
    ProjectDuplicateRequest,
    ProjectOut,
    ProjectUpdate,
    ResilienceCompareRequest,
    ResilienceCompareResponse,
    ResilienceRequest,
    ResilienceResultOut,
    ResilienceScenarioOut,
    ShiftCalendarCreate,
    ShiftCalendarOut,
    ShiftCalendarUpdate,
    ShiftWindow,
    SimCompareRequest,
    SimCompareResponse,
    SimJobOut,
    SimulationConfigIn,
    SimulationResultOut,
    SimulationRunOut,
    VerificationChecklistOut,
    Vsm4DiagramModel,
    Vsm4DiagramOut,
    VsmGraph,
    VsmKpiOut,
    WipSweepApplyRequest,
    WipSweepJobOut,
    WipSweepRequest,
    validate_wip_sweep_backorder_target,
    validate_wip_sweep_sim_config,
)
from backend.seed import (
    create_multiproduct_branch_project,
    create_simvsm_example_project,
    ensure_default_shift_calendars,
)
from backend.sim_cache import build_sim_fingerprint, find_reusable_run
from backend.sim_engine import (
    SimulationCancelledError,
    run_discrete_simulation,
    validate_sim_inputs,
)
from backend.vsm4_engine import sync_and_score_vsm4

router = APIRouter(prefix="/api", tags=["vsmtool"])


def _to_alt_out(alt: Alternative) -> AlternativeOut:
    return AlternativeOut(
        id=alt.id,
        project_id=alt.project_id,
        name=alt.name,
        description=alt.description,
        is_main=alt.is_main,
        sort_index=alt.sort_index,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        graph=VsmGraph.model_validate(json.loads(alt.graph_json)),
        updated_at=alt.updated_at,
    )


def _shift_duration_sec(start_hour: float, end_hour: float) -> float:
    """计算单班次跨度（秒），支持 end_hour < start_hour 的跨零点夜班。"""
    if end_hour > start_hour:
        return (end_hour - start_hour) * 3600.0
    if end_hour < start_hour:
        return (24.0 - start_hour + end_hour) * 3600.0
    return 0.0


def _validate_shift_windows(windows: list[ShiftWindow], label: str = "班次日历") -> None:
    """校验班次列表：禁止零时长、时段重叠（含跨零点拆分）与休息时长超限。"""
    if not windows:
        raise HTTPException(status_code=400, detail=f"{label}至少需要包含一个班次时段")
    intervals: list[tuple[float, float]] = []
    for idx, w in enumerate(windows, start=1):
        if abs(w.end_hour - w.start_hour) < 1e-9:
            raise HTTPException(
                status_code=400,
                detail=f"{label}第 {idx} 个班次开始时间不能等于结束时间",
            )
        dur_sec = _shift_duration_sec(w.start_hour, w.end_hour)
        if float(w.pause_minutes) * 60.0 >= dur_sec - 1e-6:
            raise HTTPException(
                status_code=400,
                detail=f"{label}第 {idx} 个班次工间休息时间不能大于或等于班次总时长",
            )
        if w.end_hour > w.start_hour:
            intervals.append((float(w.start_hour), float(w.end_hour)))
        else:
            intervals.append((float(w.start_hour), 24.0))
            if w.end_hour > 1e-9:
                intervals.append((0.0, float(w.end_hour)))

    intervals.sort(key=lambda pair: (pair[0], pair[1]))
    for i in range(1, len(intervals)):
        prev_s, prev_e = intervals[i - 1]
        cur_s, _ = intervals[i]
        if prev_e > cur_s + 1e-9:
            raise HTTPException(
                status_code=400,
                detail=f"{label}存在重叠班次时段（{prev_s:g}-{prev_e:g} 与 {cur_s:g} 起时段冲突）",
            )


def _parse_shift_calendar(cal: ShiftCalendar) -> ShiftCalendarOut:
    try:
        raw = json.loads(cal.shifts_json or "{}")
        if isinstance(raw, list):
            workdays = 5
            active_days = [1, 2, 3, 4, 5]
            shifts_raw = raw
        elif isinstance(raw, dict):
            workdays = int(raw.get("workdays_per_week", 5))
            active_days = raw.get("active_days") or list(range(1, min(7, max(1, workdays)) + 1))
            shifts_raw = raw.get("shifts", [])
        else:
            raise ValueError("班次日历格式无效")
        windows = [ShiftWindow.model_validate(s) for s in shifts_raw]
    except Exception:
        workdays = 5
        active_days = [1, 2, 3, 4, 5]
        windows = [ShiftWindow(start_hour=8.0, end_hour=16.0, pause_minutes=0.0)]

    daily_sec = sum(
        max(0.0, _shift_duration_sec(w.start_hour, w.end_hour) - float(w.pause_minutes) * 60.0)
        for w in windows
    )
    if daily_sec <= 0:
        daily_sec = 28800.0
    return ShiftCalendarOut(
        id=cal.id,
        project_id=cal.project_id,
        name=cal.name,
        workdays_per_week=len(active_days) if active_days else workdays,
        active_days=active_days,
        shifts=windows,
        daily_working_sec=round(daily_sec, 1),
    )


def _project_cal_map(proj: Project) -> dict[str, float]:
    return {c.id: _parse_shift_calendar(c).daily_working_sec for c in proj.shift_calendars}


def _default_readonly_calendar_out(project_id: str) -> ShiftCalendarOut:
    return ShiftCalendarOut(
        id=f"readonly-default-{project_id[:8]}",
        project_id=project_id,
        name="标准单班 8h",
        workdays_per_week=5,
        active_days=[1, 2, 3, 4, 5],
        shifts=[ShiftWindow(start_hour=8.0, end_hour=16.0, pause_minutes=0.0)],
        daily_working_sec=28800.0,
    )


def _to_project_out(proj: Project) -> ProjectOut:
    cals = (
        [_parse_shift_calendar(c) for c in proj.shift_calendars]
        if proj.shift_calendars
        else [_default_readonly_calendar_out(proj.id)]
    )
    return ProjectOut(
        id=proj.id,
        name=proj.name,
        description=proj.description,
        customer_demand_per_day=proj.customer_demand_per_day,
        available_time_sec_per_day=proj.available_time_sec_per_day,
        created_at=proj.created_at,
        updated_at=proj.updated_at,
        alternatives=[AlternativeSummaryOut.model_validate(a) for a in proj.alternatives],
        products=[ProductOut.model_validate(p) for p in proj.products],
        shift_calendars=cals,
    )


# 仿真结果读取与流动诊断已抽到共享服务（REST 与 MCP 共用），这里保留同名别名兼容既有引用
_load_stored_sim_result = load_stored_sim_result


def _load_stored_resilience_result(raw: Any) -> ResilienceResultOut:
    """读取历史/导入的韧性结果，口径缺失时同样标记为 ``legacy``。"""
    res = ResilienceResultOut.model_validate(raw)
    if isinstance(raw, dict):
        if "on_time_delivery_basis" not in raw:
            res = res.model_copy(update={"on_time_delivery_basis": "legacy"})
        if "backorder_mode" not in raw:
            res = res.model_copy(update={"backorder_mode": "legacy"})
    return res


def _snapshot_brief(
    db: Session, snapshot_id: str | None, current_graph_hash: str | None
) -> InputSnapshotBrief | None:
    """把输入快照压成历史列表里展示的摘要；快照缺失（如早期记录）时返回 None。"""
    if not snapshot_id:
        return None
    snap = db.get(InputSnapshot, snapshot_id)
    if snap is None:
        return None
    return InputSnapshotBrief(
        id=snap.id,
        input_hash=snap.input_hash,
        graph_hash=snap.graph_hash,
        node_count=snap.node_count,
        edge_count=snap.edge_count,
        product_count=snap.product_count,
        created_at=snap.created_at,
        graph_changed=(current_graph_hash is not None and current_graph_hash != snap.graph_hash),
    )


def _alt_graph_hash(db: Session, alt_id: str) -> str | None:
    """当前画布图谱的快照同口径哈希；方案不存在或图谱损坏时返回 None（不判定"已变更"）。"""
    alt = db.get(Alternative, alt_id)
    if alt is None:
        return None
    try:
        return graph_hash_from_raw(alt.graph_json)
    except (ValidationError, json.JSONDecodeError, TypeError, ValueError):
        return None


def _to_sim_run_out(
    db: Session, run: SimulationRun, current_graph_hash: str | None = None
) -> SimulationRunOut:
    return SimulationRunOut(
        id=run.id,
        alternative_id=run.alternative_id,
        status=run.status,
        config=SimulationConfigIn.model_validate(json.loads(run.config_json)),
        result=_load_stored_sim_result(json.loads(run.result_json)),
        created_at=run.created_at,
        snapshot=_snapshot_brief(db, run.snapshot_id, current_graph_hash),
    )


def _get_project_or_404(db: Session, project_id: str) -> Project:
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
        raise HTTPException(status_code=404, detail="项目不存在")
    return proj


def _get_alt_or_404(db: Session, alt_id: str) -> Alternative:
    alt = db.get(Alternative, alt_id)
    if alt is None:
        raise HTTPException(status_code=404, detail="方案不存在")
    return alt


@router.get("/health")
def health_check() -> dict[str, str]:
    return {"status": "ok", "service": "CHAGE and ASKA", "phase": "3", "version": "1.0.0"}


# ---------- Projects ----------


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(db: Session = Depends(get_db)) -> list[ProjectOut]:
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
    return [_to_project_out(p) for p in projs]


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> ProjectOut:
    proj = Project(
        name=payload.name,
        description=payload.description,
        customer_demand_per_day=payload.customer_demand_per_day,
        available_time_sec_per_day=payload.available_time_sec_per_day,
    )
    db.add(proj)
    db.flush()

    # 自动创建一个空白基线方案
    default_alt = Alternative(
        project_id=proj.id,
        name="现状图（As-Is）",
        description="初始基线方案",
        is_main=True,
        sort_index=0,
        customer_demand_per_day=payload.customer_demand_per_day,
        available_time_sec_per_day=payload.available_time_sec_per_day,
        graph_json=json.dumps({"nodes": [], "edges": []}, ensure_ascii=False),
    )
    db.add(default_alt)
    db.commit()
    ensure_default_shift_calendars(db, proj.id)
    return _to_project_out(_get_project_or_404(db, proj.id))


@router.post("/projects/template/simvsm-example", response_model=ProjectOut, status_code=201)
def create_example_template_project(db: Session = Depends(get_db)) -> ProjectOut:
    proj = create_simvsm_example_project(db)
    return _to_project_out(_get_project_or_404(db, proj.id))


@router.post("/projects/template/multiproduct-branch", response_model=ProjectOut, status_code=201)
def create_multiproduct_template_project(db: Session = Depends(get_db)) -> ProjectOut:
    proj = create_multiproduct_branch_project(db)
    return _to_project_out(_get_project_or_404(db, proj.id))


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: str, db: Session = Depends(get_db)) -> ProjectOut:
    proj = _get_project_or_404(db, project_id)
    return _to_project_out(proj)


@router.put("/projects/{project_id}", response_model=ProjectOut)
def update_project(project_id: str, payload: ProjectUpdate, db: Session = Depends(get_db)) -> ProjectOut:
    proj = _get_project_or_404(db, project_id)
    patch = payload.model_dump(exclude_none=True)
    sync_alternatives = bool(patch.pop("sync_alternatives", False))
    for field, val in patch.items():
        setattr(proj, field, val)
    # #34：勾选「同时更新已有方案」时，把新的项目默认日有效工时同步到该项目下所有方案
    # （只同步工时，不动各方案的日客户需求，避免破坏客户节点需求汇总口径）
    if sync_alternatives and "available_time_sec_per_day" in patch:
        for alt in proj.alternatives:
            alt.available_time_sec_per_day = patch["available_time_sec_per_day"]
    db.commit()
    return _to_project_out(_get_project_or_404(db, project_id))


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> Response:
    proj = _get_project_or_404(db, project_id)
    alt_ids = [a.id for a in proj.alternatives]
    db.delete(proj)
    db.commit()
    for alt_id in alt_ids:
        _cleanup_alternative_evidences_dir(alt_id)
    return Response(status_code=204)


def _remap_graph_cal_ids(graph_obj: dict[str, Any], cal_id_map: dict[str, str]) -> str:
    """将图谱节点中的旧班次日历 ID 重映射为新日历 ID，并序列化为 JSON。"""
    if cal_id_map:
        for node in graph_obj.get("nodes", []):
            if isinstance(node, dict):
                ndata = node.get("data")
                if isinstance(ndata, dict):
                    old_cal = ndata.get("shiftCalendarId")
                    if isinstance(old_cal, str) and old_cal in cal_id_map:
                        ndata["shiftCalendarId"] = cal_id_map[old_cal]
    return json.dumps(graph_obj, ensure_ascii=False)


@router.post("/projects/{project_id}/duplicate", response_model=ProjectOut, status_code=201)
def duplicate_project(
    project_id: str,
    payload: ProjectDuplicateRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> ProjectOut:
    src = _get_project_or_404(db, project_id)
    new_name = payload.name.strip() if payload and payload.name else f"{src.name} - 副本"

    new_proj = Project(
        name=new_name,
        description=src.description,
        customer_demand_per_day=src.customer_demand_per_day,
        available_time_sec_per_day=src.available_time_sec_per_day,
    )
    db.add(new_proj)
    db.flush()

    cal_id_map: dict[str, str] = {}
    for cal in src.shift_calendars:
        new_cal = ShiftCalendar(
            project_id=new_proj.id,
            name=cal.name,
            shifts_json=cal.shifts_json,
        )
        db.add(new_cal)
        db.flush()
        cal_id_map[cal.id] = new_cal.id

    for prod in src.products:
        db.add(
            Product(
                project_id=new_proj.id,
                name=prod.name,
                sku_code=prod.sku_code,
                daily_demand=prod.daily_demand,
                mix_ratio=prod.mix_ratio,
            )
        )

    for alt in src.alternatives:
        graph_obj = json.loads(alt.graph_json or '{"nodes":[],"edges":[]}')
        new_alt = Alternative(
            project_id=new_proj.id,
            name=alt.name,
            description=alt.description,
            is_main=alt.is_main,
            sort_index=alt.sort_index,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            graph_json=_remap_graph_cal_ids(graph_obj, cal_id_map),
        )
        db.add(new_alt)
        db.flush()

        vsm4 = db.scalar(
            select(InformationFlowModel).where(InformationFlowModel.alternative_id == alt.id)
        )
        if vsm4 is not None:
            db.add(
                InformationFlowModel(
                    alternative_id=new_alt.id,
                    model_json=vsm4.model_json,
                    digital_score=vsm4.digital_score,
                )
            )

    db.commit()
    return _to_project_out(_get_project_or_404(db, new_proj.id))


# ---------- 项目导出/导入（v2：附带仿真历史、韧性情景与现场证据；v3：附带输入快照） ----------

# 单个证据文件与整包证据内容的体积上限（base64 内嵌，避免导出包过大）
MAX_EVIDENCE_FILE_BYTES = 10 * 1024 * 1024
MAX_EVIDENCE_TOTAL_BYTES = 40 * 1024 * 1024
MAX_IMPORT_SIMULATIONS = 50
MAX_IMPORT_SCENARIOS = 50
MAX_IMPORT_EVIDENCES = 200
MAX_IMPORT_SNAPSHOTS = 200


def _iso_or_none(dt: Any) -> str | None:
    return dt.isoformat() if isinstance(dt, datetime) else None


def _parse_iso_datetime(raw: Any) -> datetime | None:
    """宽松解析导出包中的 ISO 时间戳；无法解析时返回 None（由数据库默认值接管）。"""
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        dt = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _decode_import_base64(raw: Any) -> bytes:
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("内容为空")
    cleaned = raw.strip()
    if cleaned.startswith("data:") and "," in cleaned:
        cleaned = cleaned.split(",", 1)[1]
    return base64.b64decode(cleaned, validate=True)


def _snapshot_hash_map(db: Session, alt_id: str) -> dict[str, str]:
    """方案下 {快照 id: input_hash}，导出时用于让历史结果引用快照。"""
    rows = db.scalars(select(InputSnapshot).where(InputSnapshot.alternative_id == alt_id)).all()
    return {snap.id: snap.input_hash for snap in rows}


def _snapshot_config_kind(config: Any) -> str:
    """区分快照里的配置对象：韧性请求（含 disruption）与仿真配置。"""
    return "resilience" if isinstance(config, dict) and "disruption" in config else "simulation"


def _export_input_snapshots(db: Session, alt_id: str) -> list[dict[str, Any]]:
    """导出该方案被历史结果引用的输入快照（含可复算输入），供导入后查看当时图谱与重跑。"""
    referenced = {
        sid
        for sid in db.scalars(
            select(SimulationRun.snapshot_id).where(SimulationRun.alternative_id == alt_id)
        ).all()
        if sid
    }
    referenced |= {
        sid
        for sid in db.scalars(
            select(ResilienceScenario.snapshot_id).where(ResilienceScenario.alternative_id == alt_id)
        ).all()
        if sid
    }
    if not referenced:
        return []

    rows = db.scalars(
        select(InputSnapshot)
        .where(InputSnapshot.id.in_(referenced))
        .order_by(InputSnapshot.created_at.asc(), InputSnapshot.id.asc())
    ).all()
    items: list[dict[str, Any]] = []
    for snap in rows:
        try:
            graph = json.loads(snap.graph_json or "{}")
            products = json.loads(snap.products_json or "[]")
            shift_calendars = json.loads(snap.shift_calendars_json or "{}")
            config = json.loads(snap.config_json or "{}")
        except json.JSONDecodeError:
            continue
        if (
            not isinstance(graph, dict)
            or not isinstance(products, list)
            or not isinstance(shift_calendars, dict)
            or not isinstance(config, dict)
        ):
            continue
        items.append(
            {
                "input_hash": snap.input_hash,
                "graph_hash": snap.graph_hash,
                "graph": graph,
                "products": products,
                "shift_calendars": shift_calendars,
                "config": config,
                "config_kind": _snapshot_config_kind(config),
                "customer_demand_per_day": snap.customer_demand_per_day,
                "available_time_sec_per_day": snap.available_time_sec_per_day,
                "daily_working_sec_override": snap.daily_working_sec_override,
                "node_count": snap.node_count,
                "edge_count": snap.edge_count,
                "product_count": snap.product_count,
                "created_at": _iso_or_none(snap.created_at),
            }
        )
    return items


def _export_simulations(db: Session, alt_id: str) -> list[dict[str, Any]]:
    """导出已完成仿真的配置与结果（不含 fingerprint，避免跨库误复用）。"""
    rows = db.scalars(
        select(SimulationRun)
        .where(SimulationRun.alternative_id == alt_id, SimulationRun.status == "completed")
        .order_by(SimulationRun.created_at.asc(), SimulationRun.id.asc())
    ).all()
    snap_hashes = _snapshot_hash_map(db, alt_id)
    items: list[dict[str, Any]] = []
    for run in rows:
        try:
            cfg = json.loads(run.config_json or "{}")
            res = json.loads(run.result_json or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(cfg, dict) or not isinstance(res, dict):
            continue
        items.append(
            {
                "status": run.status,
                "config": cfg,
                "result": res,
                "snapshot_input_hash": snap_hashes.get(run.snapshot_id) if run.snapshot_id else None,
                "created_at": _iso_or_none(run.created_at),
            }
        )
    return items


def _export_resilience_scenarios(db: Session, alt_id: str) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ResilienceScenario)
        .where(ResilienceScenario.alternative_id == alt_id)
        .order_by(ResilienceScenario.id.asc())
    ).all()
    snap_hashes = _snapshot_hash_map(db, alt_id)
    items: list[dict[str, Any]] = []
    for sc in rows:
        try:
            raw = json.loads(sc.result_json or "{}")
        except json.JSONDecodeError:
            continue
        if not isinstance(raw, dict):
            continue
        request_raw: Any = None
        if sc.request_json:
            try:
                parsed = json.loads(sc.request_json)
                request_raw = parsed if isinstance(parsed, dict) else None
            except json.JSONDecodeError:
                request_raw = None
        items.append(
            {
                "name": sc.name,
                "disruption": {
                    "disruption_type": sc.disruption_type,
                    "target_node_id": sc.target_node_id,
                    "start_day": float(raw.get("start_day", 4.0)),
                    "duration_days": sc.duration_hours / 24.0,
                    "severity": sc.severity,
                },
                "result": raw.get("result", raw),
                "request": request_raw,
                "snapshot_input_hash": snap_hashes.get(sc.snapshot_id) if sc.snapshot_id else None,
            }
        )
    return items


def _export_evidences(db: Session, alt_id: str, include_evidence: bool = True) -> list[dict[str, Any]]:
    """导出证据元数据；内容以 base64 内嵌，超限或缺失时只保留元数据并说明原因。"""
    rows = db.scalars(
        select(FieldEvidence)
        .where(FieldEvidence.alternative_id == alt_id)
        .order_by(FieldEvidence.created_at.asc(), FieldEvidence.id.asc())
    ).all()
    root = get_evidence_root().resolve()
    items: list[dict[str, Any]] = []
    total = 0
    for ev in rows:
        item: dict[str, Any] = {
            "node_id": ev.node_id,
            "kind": ev.kind,
            "filename": ev.filename,
            "mime_type": ev.mime_type,
            "size_bytes": ev.size_bytes,
            "duration_sec": ev.duration_sec,
            "note": ev.note,
            "created_at": _iso_or_none(ev.created_at),
            "content_base64": None,
            "omitted": None,
        }
        if not include_evidence:
            item["omitted"] = "include_evidence=false"
            items.append(item)
            continue
        file_path = (root / ev.storage_relpath).resolve()
        if not file_path.is_relative_to(root) or not file_path.is_file():
            item["omitted"] = "证据文件缺失或已被清理"
            items.append(item)
            continue
        blob = file_path.read_bytes()
        if len(blob) > MAX_EVIDENCE_FILE_BYTES:
            item["omitted"] = f"单文件超过 {MAX_EVIDENCE_FILE_BYTES // (1024 * 1024)} MB 上限"
        elif total + len(blob) > MAX_EVIDENCE_TOTAL_BYTES:
            item["omitted"] = f"累计超过 {MAX_EVIDENCE_TOTAL_BYTES // (1024 * 1024)} MB 上限"
        else:
            total += len(blob)
            item["content_base64"] = base64.b64encode(blob).decode("ascii")
        items.append(item)
    return items


def _restore_input_snapshots(db: Session, new_alt_id: str, raw_items: Any) -> dict[str, str]:
    """还原输入快照，返回 ``{input_hash: 新快照 id}``。

    快照内容按原样校验（图谱 / 产品 / 配置 / 班次），并重新计算哈希与包内声明的 ``input_hash``
    比对，不一致说明包被改动过，直接拒绝，避免把被改动的内容当作"可复算输入"。
    """
    if not isinstance(raw_items, list) or not raw_items:
        return {}
    if len(raw_items) > MAX_IMPORT_SNAPSHOTS:
        raise HTTPException(status_code=400, detail=f"导入的输入快照超过 {MAX_IMPORT_SNAPSHOTS} 条上限")

    hash_to_id: dict[str, str] = {}
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"输入快照 {idx} 格式无效")
        try:
            graph = VsmGraph.model_validate(item.get("graph") or {"nodes": [], "edges": []})
            products = [
                ProductOut.model_validate(p)
                for p in (item.get("products") or [])
                if isinstance(p, dict)
            ]
            kind = str(item.get("config_kind") or "simulation")
            cfg_model = ResilienceRequest if kind == "resilience" else SimulationConfigIn
            config = cfg_model.model_validate(item.get("config") or {})
            shift_calendars = {
                str(k): float(v) for k, v in (item.get("shift_calendars") or {}).items()
            }
            demand = float(item.get("customer_demand_per_day") or 0.0)
            avail = float(item.get("available_time_sec_per_day") or 0.0)
            override_raw = item.get("daily_working_sec_override")
            override = None if override_raw is None else float(override_raw)
        except (ValidationError, TypeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"输入快照 {idx} 校验失败：{exc}") from exc

        payload = build_input_payload(
            graph=graph,
            customer_demand_per_day=demand,
            available_time_sec_per_day=avail,
            config=config,
            products=products,
            shift_calendars=shift_calendars,
            daily_working_sec_override=override,
        )
        input_hash, graph_hash = compute_input_hashes(payload)
        declared = str(item.get("input_hash") or "")
        if declared and declared != input_hash:
            raise HTTPException(
                status_code=400, detail=f"输入快照 {idx} 与包内声明的哈希不一致，内容可能被改动"
            )
        if input_hash in hash_to_id:
            continue

        snap = InputSnapshot(
            alternative_id=new_alt_id,
            input_hash=input_hash,
            graph_hash=graph_hash,
            graph_json=canonical_json(payload["graph"]),
            products_json=json.dumps(
                [p.model_dump(mode="json") for p in products],
                ensure_ascii=False,
            ),
            shift_calendars_json=canonical_json(payload["shift_calendars"]),
            config_json=canonical_json(payload["config"]),
            customer_demand_per_day=demand,
            available_time_sec_per_day=avail,
            daily_working_sec_override=override,
            node_count=len(graph.nodes),
            edge_count=len(graph.edges),
            product_count=len(products),
        )
        created = _parse_iso_datetime(item.get("created_at"))
        if created is not None:
            snap.created_at = created
        db.add(snap)
        db.flush()
        hash_to_id[input_hash] = snap.id
    return hash_to_id


def _restore_simulations(
    db: Session, new_alt_id: str, raw_items: Any, snapshot_ids: dict[str, str] | None = None
) -> None:
    if not isinstance(raw_items, list) or not raw_items:
        return
    if len(raw_items) > MAX_IMPORT_SIMULATIONS:
        raise HTTPException(status_code=400, detail=f"导入的仿真记录超过 {MAX_IMPORT_SIMULATIONS} 条上限")
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"仿真记录 {idx} 格式无效")
        cfg_raw = item.get("config")
        res_raw = item.get("result")
        if not isinstance(cfg_raw, dict) or not isinstance(res_raw, dict):
            raise HTTPException(status_code=400, detail=f"仿真记录 {idx} 缺少 config / result")
        try:
            cfg = SimulationConfigIn.model_validate(cfg_raw)
            res = _load_stored_sim_result(res_raw)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=f"仿真记录 {idx} 校验失败：{exc}") from exc
        snap_hash = item.get("snapshot_input_hash")
        snapshot_id = (snapshot_ids or {}).get(str(snap_hash)) if snap_hash else None
        run = SimulationRun(
            alternative_id=new_alt_id,
            status=str(item.get("status") or "completed")[:32],
            config_json=cfg.model_dump_json(),
            result_json=res.model_dump_json(),
            # 导入的历史记录仅作展示，不参与缓存复用
            fingerprint=None,
            snapshot_id=snapshot_id,
        )
        created = _parse_iso_datetime(item.get("created_at"))
        if created is not None:
            run.created_at = created
        db.add(run)


def _restore_resilience_scenarios(
    db: Session, new_alt_id: str, raw_items: Any, snapshot_ids: dict[str, str] | None = None
) -> None:
    if not isinstance(raw_items, list) or not raw_items:
        return
    if len(raw_items) > MAX_IMPORT_SCENARIOS:
        raise HTTPException(status_code=400, detail=f"导入的韧性情景超过 {MAX_IMPORT_SCENARIOS} 条上限")
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"韧性情景 {idx} 格式无效")
        dis_raw = item.get("disruption")
        res_raw = item.get("result")
        if not isinstance(dis_raw, dict) or not isinstance(res_raw, dict):
            raise HTTPException(status_code=400, detail=f"韧性情景 {idx} 缺少 disruption / result")
        try:
            dis = DisruptionSpec.model_validate(dis_raw)
            res = _load_stored_resilience_result(res_raw)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=f"韧性情景 {idx} 校验失败：{exc}") from exc
        req_raw = item.get("request")
        snap_hash = item.get("snapshot_input_hash")
        snapshot_id = (snapshot_ids or {}).get(str(snap_hash)) if snap_hash else None
        sc = ResilienceScenario(
            alternative_id=new_alt_id,
            name=str(item.get("name") or f"导入情景 {idx}")[:200],
            disruption_type=dis.disruption_type,
            target_node_id=dis.target_node_id,
            duration_hours=dis.duration_days * 24.0,
            severity=dis.severity,
            result_json=json.dumps(
                {"start_day": dis.start_day, "result": res.model_dump()},
                ensure_ascii=False,
            ),
            request_json=(
                json.dumps(req_raw, ensure_ascii=False) if isinstance(req_raw, dict) else None
            ),
            snapshot_id=snapshot_id,
        )
        db.add(sc)


def _restore_evidences(
    db: Session,
    new_alt_id: str,
    raw_items: Any,
    pending_files: list[tuple[str, bytes]],
) -> None:
    """还原证据记录与文件内容；仅元数据（无内容）的条目不还原，避免产生无法下载的悬空记录。

    落盘路径固定为 <证据根>/<新方案 id>/<新证据 id><扩展名>，不使用导入包中的任何路径字段，
    因此不存在路径穿越风险。文件内容先登记到 pending_files，待全部方案校验通过后再统一落盘，
    避免中途失败留下孤儿文件。
    """
    if not isinstance(raw_items, list) or not raw_items:
        return
    if len(raw_items) > MAX_IMPORT_EVIDENCES:
        raise HTTPException(status_code=400, detail=f"导入的现场证据超过 {MAX_IMPORT_EVIDENCES} 条上限")

    decoded: list[tuple[dict[str, Any], bytes]] = []
    total = 0
    for idx, item in enumerate(raw_items, start=1):
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail=f"现场证据 {idx} 格式无效")
        b64 = item.get("content_base64")
        if not b64:
            continue
        try:
            blob = _decode_import_base64(b64)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"现场证据 {idx} Base64 解码失败：{exc}") from exc
        if len(blob) > MAX_EVIDENCE_FILE_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"现场证据 {idx} 超过单文件 {MAX_EVIDENCE_FILE_BYTES // (1024 * 1024)} MB 上限",
            )
        total += len(blob)
        if total > MAX_EVIDENCE_TOTAL_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"导入的证据内容累计超过 {MAX_EVIDENCE_TOTAL_BYTES // (1024 * 1024)} MB 上限",
            )
        decoded.append((item, blob))

    if not decoded:
        return

    root = get_evidence_root().resolve()
    dst_dir = (root / new_alt_id).resolve()
    if not dst_dir.is_relative_to(root) or dst_dir == root:
        raise HTTPException(status_code=400, detail="证据存储目录非法")

    for idx, (item, blob) in enumerate(decoded, start=1):
        kind = "audio" if str(item.get("kind")) == "audio" else "photo"
        filename = str(item.get("filename") or f"{kind}-{idx}")[:255]
        mime = str(item.get("mime_type") or ("audio/webm" if kind == "audio" else "image/jpeg"))[:100]
        ev_id = str(uuid.uuid4())
        relpath = f"{new_alt_id}/{ev_id}{_guess_extension(filename, mime, kind)}"
        target = (root / relpath).resolve()
        if not target.is_relative_to(root) or target == root:
            raise HTTPException(status_code=400, detail="证据存储路径非法")
        pending_files.append((relpath, blob))
        dur_raw = item.get("duration_sec")
        ev = FieldEvidence(
            id=ev_id,
            alternative_id=new_alt_id,
            node_id=str(item.get("node_id") or "")[:100],
            kind=kind,
            filename=filename,
            mime_type=mime,
            storage_relpath=relpath,
            size_bytes=len(blob),
            duration_sec=float(dur_raw) if isinstance(dur_raw, (int, float)) else None,
            note=str(item.get("note") or ""),
        )
        created = _parse_iso_datetime(item.get("created_at"))
        if created is not None:
            ev.created_at = created
        db.add(ev)


def _flush_evidence_files(pending_files: list[tuple[str, bytes]]) -> None:
    """把已登记的证据内容写入证据根目录（路径均已通过 is_relative_to 校验）。"""
    if not pending_files:
        return
    root = get_evidence_root().resolve()
    for relpath, blob in pending_files:
        target = (root / relpath).resolve()
        if not target.is_relative_to(root) or target == root:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(blob)


@router.get("/projects/{project_id}/export")
def export_project(
    project_id: str,
    include_evidence: bool = Query(default=True, description="是否内嵌证据文件内容（false 时仅导出元数据）"),
    db: Session = Depends(get_db),
) -> Response:
    proj = _get_project_or_404(db, project_id)
    alt_items: list[dict[str, Any]] = []
    for alt in proj.alternatives:
        vsm4 = db.scalar(
            select(InformationFlowModel).where(InformationFlowModel.alternative_id == alt.id)
        )
        item: dict[str, Any] = {
            "name": alt.name,
            "description": alt.description,
            "is_main": alt.is_main,
            "sort_index": alt.sort_index,
            "customer_demand_per_day": alt.customer_demand_per_day,
            "available_time_sec_per_day": alt.available_time_sec_per_day,
            "graph": json.loads(alt.graph_json or '{"nodes":[],"edges":[]}'),
            "simulations": _export_simulations(db, alt.id),
            "resilience_scenarios": _export_resilience_scenarios(db, alt.id),
            "input_snapshots": _export_input_snapshots(db, alt.id),
            "evidence": _export_evidences(db, alt.id, include_evidence=include_evidence),
        }
        if vsm4 is not None:
            item["vsm4_model"] = json.loads(vsm4.model_json or "{}")
            item["vsm4_digital_score"] = vsm4.digital_score
        alt_items.append(item)

    bundle = {
        "format": "vsmtool-project",
        "version": 3,
        "project": {
            "name": proj.name,
            "description": proj.description,
            "customer_demand_per_day": proj.customer_demand_per_day,
            "available_time_sec_per_day": proj.available_time_sec_per_day,
        },
        "products": [
            {
                "name": p.name,
                "sku_code": p.sku_code,
                "daily_demand": p.daily_demand,
                "mix_ratio": p.mix_ratio,
            }
            for p in proj.products
        ],
        "shift_calendars": [
            {
                "id": c.id,
                "name": c.name,
                "shifts_json": c.shifts_json,
            }
            for c in proj.shift_calendars
        ],
        "alternatives": alt_items,
    }
    filename = quote(f"{proj.name}.vsmproj.json")
    return Response(
        content=json.dumps(bundle, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


def _parse_positive_float(raw: Any, default: float, label: str) -> float:
    if raw is None or raw == "":
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"{label} 必须为有效数值") from exc
    if not math.isfinite(val) or val <= 0:
        raise HTTPException(status_code=400, detail=f"{label} 必须大于 0")
    return val


def _validate_shift_json(raw_str: Any, cal_name: str) -> str:
    text = "{}" if raw_str is None else str(raw_str)
    try:
        raw = json.loads(text)
    except (TypeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"班次日历「{cal_name}」不是合法 JSON") from exc

    if isinstance(raw, list):
        shifts_raw = raw
    elif isinstance(raw, dict):
        shifts_raw = raw.get("shifts", [])
    else:
        raise HTTPException(status_code=400, detail=f"班次日历「{cal_name}」格式不正确")

    if not isinstance(shifts_raw, list):
        raise HTTPException(status_code=400, detail=f"班次日历「{cal_name}」缺少 shifts 列表")
    windows: list[ShiftWindow] = []
    for s in shifts_raw:
        try:
            windows.append(ShiftWindow.model_validate(s))
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=f"班次日历「{cal_name}」时段校验失败：{exc}") from exc
    _validate_shift_windows(windows, label=f"班次日历「{cal_name}」")
    return text


@router.post("/projects/import", response_model=ProjectOut, status_code=201)
def import_project(payload: dict[str, Any] = Body(...), db: Session = Depends(get_db)) -> ProjectOut:
    # 支持完整 .vsmproj.json 打包格式，也兼容单方案 .vsm.json 格式
    if isinstance(payload.get("project"), dict) and isinstance(payload.get("alternatives"), list):
        p_meta = payload["project"]
        alts_raw = [a for a in payload["alternatives"] if isinstance(a, dict)]
        if not alts_raw:
            raise HTTPException(status_code=400, detail="导入的项目文件缺少方案数据")

        proj_demand = _parse_positive_float(
            p_meta.get("customer_demand_per_day"), 400.0, "项目日客户需求"
        )
        proj_avail = _parse_positive_float(
            p_meta.get("available_time_sec_per_day"), 28800.0, "项目日有效工时"
        )

        validated_cals: list[tuple[str | None, str, str]] = []
        for cal in payload.get("shift_calendars") or []:
            if not isinstance(cal, dict):
                continue
            cname = str(cal.get("name") or "默认班次").strip() or "默认班次"
            shifts_text = _validate_shift_json(cal.get("shifts_json"), cname)
            old_id = str(cal["id"]) if cal.get("id") else None
            validated_cals.append((old_id, cname, shifts_text))

        validated_prods: list[tuple[str, str, float, float]] = []
        for prod in payload.get("products") or []:
            if not isinstance(prod, dict) or not prod.get("name"):
                continue
            p_dem = _parse_positive_float(prod.get("daily_demand"), 100.0, f"产品「{prod['name']}」日需求")
            p_mix = _parse_positive_float(prod.get("mix_ratio"), 1.0, f"产品「{prod['name']}」占比")
            if p_mix > 1.0:
                raise HTTPException(status_code=400, detail=f"产品「{prod['name']}」占比不能超过 1.0")
            validated_prods.append(
                (str(prod["name"]), str(prod.get("sku_code") or ""), p_dem, p_mix)
            )

        # 确保仅有一个主基线方案
        raw_mains = [bool(a.get("is_main", False)) for a in alts_raw]
        main_idx = raw_mains.index(True) if any(raw_mains) else 0

        validated_alts: list[dict[str, Any]] = []
        for idx, alt_raw in enumerate(alts_raw):
            graph_obj = alt_raw.get("graph") if isinstance(alt_raw.get("graph"), dict) else {"nodes": [], "edges": []}
            try:
                validated_graph = VsmGraph.model_validate(graph_obj).model_dump()
            except ValidationError as exc:
                raise HTTPException(status_code=400, detail=f"方案 {idx + 1} 图谱数据无效：{exc}") from exc
            alt_demand = _parse_positive_float(
                alt_raw.get("customer_demand_per_day"), proj_demand, f"方案 {idx + 1} 日客户需求"
            )
            alt_avail = _parse_positive_float(
                alt_raw.get("available_time_sec_per_day"), proj_avail, f"方案 {idx + 1} 日有效工时"
            )
            try:
                sort_idx = int(alt_raw.get("sort_index", idx))
            except (TypeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"方案 {idx + 1} sort_index 无效") from exc

            validated_alts.append(
                {
                    "name": str(alt_raw.get("name") or f"方案 {idx + 1}"),
                    "description": str(alt_raw.get("description") or ""),
                    "is_main": idx == main_idx,
                    "sort_index": sort_idx,
                    "customer_demand_per_day": alt_demand,
                    "available_time_sec_per_day": alt_avail,
                    "graph": validated_graph,
                    "vsm4_model": alt_raw.get("vsm4_model"),
                    "vsm4_digital_score": alt_raw.get("vsm4_digital_score"),
                    "raw": alt_raw,
                }
            )

        try:
            new_proj = Project(
                name=str(p_meta.get("name") or "导入项目").strip()[:200] or "导入项目",
                description=str(p_meta.get("description") or ""),
                customer_demand_per_day=proj_demand,
                available_time_sec_per_day=proj_avail,
            )
            db.add(new_proj)
            db.flush()

            cal_id_map: dict[str, str] = {}
            for old_id, cname, shifts_text in validated_cals:
                new_cal = ShiftCalendar(
                    project_id=new_proj.id,
                    name=cname,
                    shifts_json=shifts_text,
                )
                db.add(new_cal)
                db.flush()
                if old_id:
                    cal_id_map[old_id] = new_cal.id

            for pname, sku, pdem, pmix in validated_prods:
                db.add(
                    Product(
                        project_id=new_proj.id,
                        name=pname,
                        sku_code=sku,
                        daily_demand=pdem,
                        mix_ratio=pmix,
                    )
                )

            pending_evidence_files: list[tuple[str, bytes]] = []
            for alt_item in validated_alts:
                new_alt = Alternative(
                    project_id=new_proj.id,
                    name=alt_item["name"],
                    description=alt_item["description"],
                    is_main=alt_item["is_main"],
                    sort_index=alt_item["sort_index"],
                    customer_demand_per_day=alt_item["customer_demand_per_day"],
                    available_time_sec_per_day=alt_item["available_time_sec_per_day"],
                    graph_json=_remap_graph_cal_ids(alt_item["graph"], cal_id_map),
                )
                db.add(new_alt)
                db.flush()

                if isinstance(alt_item["vsm4_model"], dict):
                    db.add(
                        InformationFlowModel(
                            alternative_id=new_alt.id,
                            model_json=json.dumps(alt_item["vsm4_model"], ensure_ascii=False),
                            digital_score=float(alt_item["vsm4_digital_score"] or 0.0),
                        )
                    )

                # v2 扩展：还原仿真历史 / 韧性情景 / 现场证据（v1 包无这些字段，直接跳过）
                # v3 扩展：先还原输入快照，再让仿真历史 / 韧性情景按 input_hash 关联快照
                alt_raw = alt_item["raw"]
                snapshot_ids = _restore_input_snapshots(
                    db, new_alt.id, alt_raw.get("input_snapshots")
                )
                _restore_simulations(db, new_alt.id, alt_raw.get("simulations"), snapshot_ids)
                _restore_resilience_scenarios(
                    db, new_alt.id, alt_raw.get("resilience_scenarios"), snapshot_ids
                )
                _restore_evidences(db, new_alt.id, alt_raw.get("evidence"), pending_evidence_files)

            _flush_evidence_files(pending_evidence_files)
            db.commit()
        except Exception:
            db.rollback()
            raise

        if not validated_cals:
            ensure_default_shift_calendars(db, new_proj.id)
        return _to_project_out(_get_project_or_404(db, new_proj.id))

    if isinstance(payload.get("graph"), dict) or isinstance(payload.get("nodes"), list):
        graph_obj = payload["graph"] if isinstance(payload.get("graph"), dict) else payload
        try:
            validated_graph = VsmGraph.model_validate(graph_obj)
        except ValidationError as exc:
            raise HTTPException(status_code=400, detail=f"图谱数据无效：{exc}") from exc
        cust_sum = sum(
            float((n.data or {}).get("dailyDemand") or 0.0)
            for n in validated_graph.nodes
            if n.type == "customer" and float((n.data or {}).get("dailyDemand") or 0.0) > 0
        )
        default_dem = cust_sum if cust_sum > 0 else 400.0
        demand = _parse_positive_float(payload.get("customer_demand_per_day"), default_dem, "日客户需求")
        avail = _parse_positive_float(payload.get("available_time_sec_per_day"), 28800.0, "日有效工时")
        try:
            new_proj = Project(
                name=str(payload.get("name") or "导入单方案项目").strip()[:200] or "导入单方案项目",
                description=str(payload.get("description") or "由单方案 JSON 导入"),
                customer_demand_per_day=demand,
                available_time_sec_per_day=avail,
            )
            db.add(new_proj)
            db.flush()
            db.add(
                Alternative(
                    project_id=new_proj.id,
                    name=str(payload.get("name") or "现状图（As-Is）"),
                    description=str(payload.get("description") or ""),
                    is_main=True,
                    sort_index=0,
                    customer_demand_per_day=demand,
                    available_time_sec_per_day=avail,
                    graph_json=validated_graph.model_dump_json(),
                )
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        ensure_default_shift_calendars(db, new_proj.id)
        return _to_project_out(_get_project_or_404(db, new_proj.id))

    raise HTTPException(status_code=400, detail="不支持的项目 JSON 格式：请提供 .vsmproj.json 或含 graph.nodes 的文件")


# ---------- Products ----------


def _assert_product_name_unique(
    db: Session, project_id: str, name: str, exclude_id: str | None = None
) -> None:
    """同一项目内产品名唯一（#35 复审拍板）：重名一律 409，``cascade=true`` 也不能绕过。

    与「改名后节点内出现重复产品键」的 409 相互独立：后者只在迁移引用时触发，本校验在写入前生效。
    """
    stmt = select(Product).where(Product.project_id == project_id, Product.name == name)
    if exclude_id is not None:
        stmt = stmt.where(Product.id != exclude_id)
    if db.scalar(stmt) is not None:
        raise HTTPException(status_code=409, detail=f"产品名称「{name}」已存在，请改用其他名称")


@router.post("/projects/{project_id}/products", response_model=ProductOut, status_code=201)
def create_product(project_id: str, payload: ProductCreate, db: Session = Depends(get_db)) -> Product:
    _get_project_or_404(db, project_id)
    name = payload.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="产品名称不能为空")
    _assert_product_name_unique(db, project_id, name)
    prod = Product(project_id=project_id, **{**payload.model_dump(), "name": name})
    db.add(prod)
    db.commit()
    db.refresh(prod)
    return prod


def _plan_product_ref_migration(
    graph_obj: dict, rename_map: dict[str, str]
) -> tuple[list[str], list[str], list[tuple[dict, dict]]]:
    """扫描图谱中的产品族引用并规划改名迁移（只读，不修改 ``graph_obj``）。

    覆盖三处引用：节点 ``productName`` 文本中的产品名 token、``productEntries[].productName``、
    ``setupMatrix`` 的行键与列键。返回 ``(引用节点标签, 冲突节点标签, 待应用补丁)``；
    补丁为 ``(node.data, patch)``，由 ``_apply_product_ref_patches`` 写回。
    迁移后同一节点内出现重复产品键即视为冲突（宁可拒绝，也不静默丢数据）。
    """
    refs: list[str] = []
    conflicts: list[str] = []
    patches: list[tuple[dict, dict]] = []

    for node in graph_obj.get("nodes", []):
        if not isinstance(node, dict):
            continue
        ndata = node.get("data")
        if not isinstance(ndata, dict):
            continue
        node_lbl = str(ndata.get("label") or node.get("id") or "")
        patch: dict = {}
        hit = False
        conflict = False

        raw_pname = str(ndata.get("productName") or "").strip()
        if raw_pname:
            toks = _split_product_tokens(raw_pname)
            if any(t in rename_map for t in toks):
                hit = True
                new_toks = [rename_map.get(t, t) for t in toks]
                if len(set(new_toks)) != len(new_toks):
                    conflict = True
                else:
                    patch["productName"] = ", ".join(new_toks)

        entries = ndata.get("productEntries")
        if isinstance(entries, list):
            names = [
                str(row.get("productName") or "").strip() if isinstance(row, dict) else ""
                for row in entries
            ]
            if any(nm in rename_map for nm in names if nm):
                hit = True
                new_names = [rename_map.get(nm, nm) if nm else "" for nm in names]
                kept = [nm for nm in new_names if nm]
                if len(set(kept)) != len(kept):
                    conflict = True
                else:
                    patch["productEntries"] = new_names

        matrix = ndata.get("setupMatrix")
        if isinstance(matrix, dict) and matrix:
            src_keys = list(matrix.keys())
            new_src = [rename_map.get(k, k) for k in src_keys]
            matrix_hit = any(k in rename_map for k in src_keys)
            matrix_conflict = len(set(new_src)) != len(new_src)
            row_plans: list[tuple[list[str], list] | None] = []
            for targets in matrix.values():
                if not isinstance(targets, dict):
                    row_plans.append(None)
                    continue
                dst_keys = list(targets.keys())
                new_dst = [rename_map.get(k, k) for k in dst_keys]
                if any(k in rename_map for k in dst_keys):
                    matrix_hit = True
                if len(set(new_dst)) != len(new_dst):
                    matrix_conflict = True
                row_plans.append((new_dst, [targets[k] for k in dst_keys]))
            if matrix_hit:
                hit = True
                if matrix_conflict:
                    conflict = True
                else:
                    new_matrix: dict = {}
                    for new_s, src, plan in zip(new_src, src_keys, row_plans):
                        if plan is None:
                            new_matrix[new_s] = matrix[src]
                        else:
                            new_dst, vals = plan
                            new_matrix[new_s] = dict(zip(new_dst, vals))
                    patch["setupMatrix"] = new_matrix

        if hit:
            refs.append(node_lbl)
        if conflict:
            conflicts.append(node_lbl)
        elif hit and patch:
            patches.append((ndata, patch))

    return refs, conflicts, patches


def _apply_product_ref_patches(patches: list[tuple[dict, dict]]) -> None:
    """把 ``_plan_product_ref_migration`` 规划好的改名补丁写回节点 data。"""
    for ndata, patch in patches:
        if "productName" in patch:
            ndata["productName"] = patch["productName"]
        if "productEntries" in patch:
            entries = ndata.get("productEntries") or []
            for row, new_name in zip(entries, patch["productEntries"]):
                if isinstance(row, dict) and new_name:
                    row["productName"] = new_name
        if "setupMatrix" in patch:
            ndata["setupMatrix"] = patch["setupMatrix"]


@router.put("/products/{product_id}", response_model=ProductOut)
def update_product(
    product_id: str,
    payload: ProductUpdate,
    cascade: bool = False,
    db: Session = Depends(get_db),
) -> Product:
    """编辑产品族（#35）。

    名称 / SKU 变更会影响节点引用（``productName`` token、``productEntries``、``setupMatrix``
    行列键），因此默认与删除一致：仍被引用时返回 409；显式 ``cascade=true`` 才同步迁移这些引用。
    日需求量与混线占比不涉及引用，直接更新。删除语义不变（``delete_product`` 仍不清理
    ``setupMatrix``）。
    """
    prod = db.get(Product, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="产品族不存在")

    new_name = prod.name
    if payload.name is not None:
        new_name = payload.name.strip()
        if not new_name:
            raise HTTPException(status_code=400, detail="产品名称不能为空")
    new_sku = prod.sku_code
    if payload.sku_code is not None:
        new_sku = payload.sku_code.strip()

    rename_map: dict[str, str] = {}
    if new_name != prod.name:
        rename_map[prod.name] = new_name
    if new_sku != prod.sku_code and prod.sku_code and prod.sku_code not in rename_map:
        rename_map[prod.sku_code] = new_sku

    if rename_map:
        proj = _get_project_or_404(db, prod.project_id)
        refs: list[str] = []
        conflicts: list[str] = []
        plans: list[tuple[Alternative, dict, list[tuple[dict, dict]]]] = []
        for alt in proj.alternatives:
            graph_obj = json.loads(alt.graph_json or '{"nodes":[],"edges":[]}')
            alt_refs, alt_conflicts, patches = _plan_product_ref_migration(graph_obj, rename_map)
            refs.extend(f"{alt.name}/{lbl}" for lbl in alt_refs)
            conflicts.extend(f"{alt.name}/{lbl}" for lbl in alt_conflicts)
            if patches:
                plans.append((alt, graph_obj, patches))

        if refs and not cascade:
            raise HTTPException(
                status_code=409,
                detail=f"产品族「{prod.name}」正被以下节点引用：{'、'.join(refs[:5])}",
            )
        if conflicts:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"改名后会在以下节点产生重复的产品引用：{'、'.join(conflicts[:5])}，"
                    "请先清理这些引用或改用其他名称"
                ),
            )
        if new_name != prod.name:
            _assert_product_name_unique(db, prod.project_id, new_name, exclude_id=prod.id)
        for alt, graph_obj, patches in plans:
            _apply_product_ref_patches(patches)
            alt.graph_json = json.dumps(graph_obj, ensure_ascii=False)

    prod.name = new_name
    prod.sku_code = new_sku
    if payload.daily_demand is not None:
        prod.daily_demand = payload.daily_demand
    if payload.mix_ratio is not None:
        prod.mix_ratio = payload.mix_ratio
    db.commit()
    db.refresh(prod)
    return prod


@router.delete("/products/{product_id}", status_code=204)
def delete_product(
    product_id: str, cascade: bool = False, db: Session = Depends(get_db)
) -> Response:
    prod = db.get(Product, product_id)
    if prod is None:
        raise HTTPException(status_code=404, detail="产品族不存在")
    proj = _get_project_or_404(db, prod.project_id)
    prod_keys = {k for k in (prod.name, prod.sku_code, prod.id) if k}
    refs: list[str] = []

    for alt in proj.alternatives:
        graph_obj = json.loads(alt.graph_json or '{"nodes":[],"edges":[]}')
        changed = False
        for node in graph_obj.get("nodes", []):
            if not isinstance(node, dict):
                continue
            ndata = node.get("data")
            if not isinstance(ndata, dict):
                continue
            node_lbl = str(ndata.get("label") or node.get("id") or "")
            hit = False

            raw_pname = str(ndata.get("productName") or "").strip()
            if raw_pname:
                toks = _split_product_tokens(raw_pname)
                kept = [t for t in toks if t not in prod_keys]
                if len(kept) != len(toks):
                    hit = True
                    if cascade:
                        if kept:
                            ndata["productName"] = ", ".join(kept)
                        else:
                            ndata.pop("productName", None)
                        changed = True

            entries = ndata.get("productEntries")
            if isinstance(entries, list):
                kept_entries = [
                    r
                    for r in entries
                    if not (
                        isinstance(r, dict)
                        and str(r.get("productName") or "").strip() in prod_keys
                    )
                ]
                if len(kept_entries) != len(entries):
                    hit = True
                    if cascade:
                        ndata["productEntries"] = kept_entries
                        changed = True

            if hit:
                refs.append(f"{alt.name}/{node_lbl}")
        if cascade and changed:
            alt.graph_json = json.dumps(graph_obj, ensure_ascii=False)

    if refs and not cascade:
        raise HTTPException(
            status_code=409,
            detail=f"产品族「{prod.name}」正被以下节点引用：{'、'.join(refs[:5])}",
        )

    db.delete(prod)
    db.commit()
    return Response(status_code=204)


# ---------- Shift Calendars ----------


@router.get("/projects/{project_id}/shift-calendars", response_model=list[ShiftCalendarOut])
def list_shift_calendars(project_id: str, db: Session = Depends(get_db)) -> list[ShiftCalendarOut]:
    proj = _get_project_or_404(db, project_id)
    if not proj.shift_calendars:
        return [_default_readonly_calendar_out(proj.id)]
    return [_parse_shift_calendar(c) for c in proj.shift_calendars]


@router.post("/projects/{project_id}/shift-calendars", response_model=ShiftCalendarOut, status_code=201)
def create_shift_calendar(
    project_id: str, payload: ShiftCalendarCreate, db: Session = Depends(get_db)
) -> ShiftCalendarOut:
    _get_project_or_404(db, project_id)
    _validate_shift_windows(payload.shifts, label=f"班次日历「{payload.name}」")
    cal = ShiftCalendar(
        project_id=project_id,
        name=payload.name,
        shifts_json=json.dumps(
            {
                "workdays_per_week": len(payload.active_days) if payload.active_days else payload.workdays_per_week,
                "active_days": payload.active_days,
                "shifts": [w.model_dump() for w in payload.shifts],
            },
            ensure_ascii=False,
        ),
    )
    db.add(cal)
    db.commit()
    db.refresh(cal)
    return _parse_shift_calendar(cal)


@router.put("/shift-calendars/{cal_id}", response_model=ShiftCalendarOut)
def update_shift_calendar(
    cal_id: str, payload: ShiftCalendarUpdate, db: Session = Depends(get_db)
) -> ShiftCalendarOut:
    cal = db.get(ShiftCalendar, cal_id)
    if cal is None:
        raise HTTPException(status_code=404, detail="班次日历不存在")
    parsed = _parse_shift_calendar(cal)
    next_shifts = payload.shifts if payload.shifts is not None else parsed.shifts
    _validate_shift_windows(next_shifts, label=f"班次日历「{payload.name or cal.name}」")
    next_days = payload.active_days if payload.active_days is not None else parsed.active_days
    next_wd = len(next_days) if next_days else (payload.workdays_per_week or parsed.workdays_per_week)
    if payload.name is not None:
        cal.name = payload.name
    cal.shifts_json = json.dumps(
        {
            "workdays_per_week": next_wd,
            "active_days": next_days,
            "shifts": [w.model_dump() for w in next_shifts],
        },
        ensure_ascii=False,
    )
    db.commit()
    db.refresh(cal)
    return _parse_shift_calendar(cal)


@router.delete("/shift-calendars/{cal_id}", status_code=204)
def delete_shift_calendar(
    cal_id: str, cascade: bool = False, db: Session = Depends(get_db)
) -> Response:
    cal = db.get(ShiftCalendar, cal_id)
    if cal is None:
        raise HTTPException(status_code=404, detail="班次日历不存在")
    proj = _get_project_or_404(db, cal.project_id)
    refs: list[str] = []

    for alt in proj.alternatives:
        graph_obj = json.loads(alt.graph_json or '{"nodes":[],"edges":[]}')
        changed = False
        for node in graph_obj.get("nodes", []):
            if not isinstance(node, dict):
                continue
            ndata = node.get("data")
            if not isinstance(ndata, dict):
                continue
            if ndata.get("shiftCalendarId") == cal_id:
                node_lbl = str(ndata.get("label") or node.get("id") or "")
                refs.append(f"{alt.name}/{node_lbl}")
                if cascade:
                    ndata.pop("shiftCalendarId", None)
                    changed = True
        if cascade and changed:
            alt.graph_json = json.dumps(graph_obj, ensure_ascii=False)

    if refs and not cascade:
        raise HTTPException(
            status_code=409,
            detail=f"班次日历「{cal.name}」正被以下节点引用：{'、'.join(refs[:5])}",
        )

    db.delete(cal)
    db.commit()
    return Response(status_code=204)


# ---------- Alternatives ----------


@router.post("/projects/{project_id}/alternatives", response_model=AlternativeOut, status_code=201)
def create_alternative(
    project_id: str, payload: AlternativeCreate, db: Session = Depends(get_db)
) -> AlternativeOut:
    proj = _get_project_or_404(db, project_id)
    next_idx = max((a.sort_index for a in proj.alternatives), default=-1) + 1
    if payload.is_main:
        for existing in proj.alternatives:
            existing.is_main = False

    alt = Alternative(
        project_id=project_id,
        name=payload.name,
        description=payload.description,
        is_main=payload.is_main or len(proj.alternatives) == 0,
        sort_index=next_idx,
        customer_demand_per_day=payload.customer_demand_per_day or proj.customer_demand_per_day,
        available_time_sec_per_day=payload.available_time_sec_per_day or proj.available_time_sec_per_day,
        graph_json=payload.graph.model_dump_json(),
    )
    db.add(alt)
    proj.updated_at = _utcnow()
    db.commit()
    db.refresh(alt)
    return _to_alt_out(alt)


@router.get("/alternatives/{alt_id}", response_model=AlternativeOut)
def get_alternative(alt_id: str, db: Session = Depends(get_db)) -> AlternativeOut:
    return _to_alt_out(_get_alt_or_404(db, alt_id))


@router.put("/alternatives/{alt_id}", response_model=AlternativeOut)
def update_alternative(
    alt_id: str, payload: AlternativeUpdate, db: Session = Depends(get_db)
) -> AlternativeOut:
    alt = _get_alt_or_404(db, alt_id)
    if payload.name is not None:
        alt.name = payload.name
    if payload.description is not None:
        alt.description = payload.description
    if payload.customer_demand_per_day is not None:
        alt.customer_demand_per_day = payload.customer_demand_per_day
    if payload.available_time_sec_per_day is not None:
        alt.available_time_sec_per_day = payload.available_time_sec_per_day
    if payload.graph is not None:
        alt.graph_json = payload.graph.model_dump_json()
    proj = _get_project_or_404(db, alt.project_id)
    if payload.is_main is True:
        for other in proj.alternatives:
            other.is_main = other.id == alt.id
    elif payload.is_main is False:
        alt.is_main = False

    proj.updated_at = _utcnow()
    db.commit()
    db.refresh(alt)
    return _to_alt_out(alt)


@router.post("/alternatives/{alt_id}/clone", response_model=AlternativeOut, status_code=201)
def clone_alternative(
    alt_id: str, payload: AlternativeCloneRequest, db: Session = Depends(get_db)
) -> AlternativeOut:
    src = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, src.project_id)
    next_idx = max((a.sort_index for a in proj.alternatives), default=-1) + 1
    cloned = Alternative(
        project_id=src.project_id,
        name=payload.name,
        description=payload.description or f"复制自：{src.name}",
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
    _copy_alternative_evidences(db, src.id, cloned.id)
    proj.updated_at = _utcnow()
    db.commit()
    db.refresh(cloned)
    return _to_alt_out(cloned)


@router.delete("/alternatives/{alt_id}", status_code=204)
def delete_alternative(alt_id: str, db: Session = Depends(get_db)) -> Response:
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    if len(proj.alternatives) <= 1:
        raise HTTPException(status_code=400, detail="项目至少需要保留一个方案")
    was_main = alt.is_main
    db.delete(alt)
    db.flush()
    if was_main:
        remaining = [a for a in proj.alternatives if a.id != alt_id]
        if remaining:
            remaining[0].is_main = True
    proj.updated_at = _utcnow()
    db.commit()
    _cleanup_alternative_evidences_dir(alt_id)
    return Response(status_code=204)


# ---------- Static KPI & Multi-Alternative Compare ----------


@router.get("/alternatives/{alt_id}/kpis", response_model=VsmKpiOut)
def get_alternative_kpis(alt_id: str, db: Session = Depends(get_db)) -> VsmKpiOut:
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    return calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        shift_calendars=_project_cal_map(proj),
        products=[ProductOut.model_validate(p) for p in proj.products],
    )


@router.post("/kpis/calculate", response_model=VsmKpiOut)
def calculate_kpis_preview(payload: KpiCalculateRequest) -> VsmKpiOut:
    """无状态即时计算（前端编辑画布参数时可直接调用预览 KPI）。"""
    return calculate_vsm_kpis(
        graph=payload.graph,
        customer_demand_per_day=payload.customer_demand_per_day,
        available_time_sec_per_day=payload.available_time_sec_per_day,
        shift_calendars=payload.shift_calendars,
        products=payload.products,
    )


@router.post("/alternatives/{alt_id}/flow-diagnostics", response_model=FlowDiagnosticsOut)
def diagnose_alternative_flow(
    alt_id: str,
    payload: FlowDiagnosticsRequest | None = Body(default=None),
    db: Session = Depends(get_db),
) -> FlowDiagnosticsOut:
    """工厂物理学流动诊断（V1.1.1）：统一计量边界下的吞吐 / 在制品 / 流动时间与静态理论基准。

    默认自动关联最新一条已完成且有结果的仿真记录；显式传 ``simulation_run_id`` 时只读该记录，
    且要求该记录已完成、结果非空，否则返回 404 并说明原因。
    没有任何仿真记录时按静态口径估算（``data_source_mode = static_estimate``）。
    输入版本判定（快照 / 指纹匹配 / 未核验）与计算流程见 ``flow_diagnostics_service``。
    """
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    req = payload or FlowDiagnosticsRequest()

    try:
        return build_flow_diagnostics_for_alternative(
            db,
            alt,
            shift_calendars=_project_cal_map(proj),
            boundary=req.boundary,
            simulation_run_id=req.simulation_run_id,
            subrange_start_id=req.subrange_start_id,
            subrange_end_id=req.subrange_end_id,
            force_curves=req.force_curves,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/projects/{project_id}/compare", response_model=CompareResponse)
def compare_project_alternatives(
    project_id: str, payload: CompareRequest, db: Session = Depends(get_db)
) -> CompareResponse:
    proj = _get_project_or_404(db, project_id)
    alts = list(proj.alternatives)
    if payload.alternative_ids:
        id_set = set(payload.alternative_ids)
        alts = [a for a in alts if a.id in id_set]
    if not alts:
        raise HTTPException(status_code=400, detail="未匹配到可供对比的方案")
    return compare_alternatives(
        project_id=project_id,
        alternatives=alts,
        baseline_id=payload.baseline_id,
        shift_calendars=_project_cal_map(proj),
        products=[ProductOut.model_validate(p) for p in proj.products],
    )


@router.post("/projects/{project_id}/compare-simulations", response_model=SimCompareResponse)
def compare_project_simulations(
    project_id: str, payload: SimCompareRequest, db: Session = Depends(get_db)
) -> SimCompareResponse:
    """对项目下各方案运行同配置（或复用输入指纹一致的缓存）DES 仿真并输出并排对比。"""
    proj = _get_project_or_404(db, project_id)
    alts = list(proj.alternatives)
    if payload.alternative_ids:
        id_set = set(payload.alternative_ids)
        alts = [a for a in alts if a.id in id_set]
    if not alts:
        raise HTTPException(status_code=400, detail="未匹配到可供仿真对比的方案")

    # 整改 A3（P1-03）：不再静默把预热期改写为总仿真天数的 20%；预热 ≥ 总天数已由
    # SimulationConfigIn 校验器在请求解析阶段拒绝，这里只做显式兜底报错。
    cfg = payload.config
    if cfg.warmup_days >= cfg.sim_days:
        raise HTTPException(status_code=400, detail="预热天数必须小于总仿真天数")

    daily_sec_override: float | None = None
    if cfg.shift_calendar_id:
        cal = db.get(ShiftCalendar, cfg.shift_calendar_id)
        if cal is not None and cal.project_id == proj.id:
            daily_sec_override = _parse_shift_calendar(cal).daily_working_sec

    products = [ProductOut.model_validate(p) for p in proj.products]
    cal_map = _project_cal_map(proj)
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
        if payload.use_latest_saved:
            # 仅复用输入指纹完全一致的历史结果，避免改图/改产品/改班次/改配置后仍读到旧仿真
            cached = find_reusable_run(db, alt.id, fingerprint)
            if cached is not None:
                sim_map[alt.id] = (_load_stored_sim_result(json.loads(cached.result_json)), True)
                continue

        # 整改 A5（P1-06）：工艺参数无效（如工序缺少有效正 CT）时返回 400，而不是 500
        try:
            res = run_discrete_simulation(
                graph=graph,
                customer_demand_per_day=alt.customer_demand_per_day,
                available_time_sec_per_day=alt.available_time_sec_per_day,
                config=cfg,
                products=products,
                daily_working_sec_override=daily_sec_override,
                shift_calendars=cal_map,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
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
            result_json=res.model_dump_json(),
            fingerprint=fingerprint,
            snapshot_id=snapshot.id,
        )
        db.add(run)
        db.flush()
        _prune_old_simulation_runs(db, alt.id, keep=20)
        prune_orphan_snapshots(db, alt.id)
        sim_map[alt.id] = (res, False)

    db.commit()
    return compare_simulations(
        project_id=project_id,
        alternatives=alts,
        sim_map=sim_map,
        baseline_id=payload.baseline_id,
    )


# ---------- JSON & Excel Export / Import ----------


@router.get("/alternatives/{alt_id}/export/json")
def export_alternative_json(alt_id: str, db: Session = Depends(get_db)) -> Response:
    alt = _get_alt_or_404(db, alt_id)
    data = {
        "name": alt.name,
        "description": alt.description,
        "customer_demand_per_day": alt.customer_demand_per_day,
        "available_time_sec_per_day": alt.available_time_sec_per_day,
        "graph": json.loads(alt.graph_json),
    }
    filename = quote(f"{alt.name}.vsm.json")
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.get("/alternatives/{alt_id}/export/excel")
def export_alternative_excel(alt_id: str, db: Session = Depends(get_db)) -> Response:
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    kpis = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        shift_calendars=_project_cal_map(proj),
        products=[ProductOut.model_validate(p) for p in proj.products],
    )
    content = export_alternative_to_xlsx(alt.name, graph, kpis)
    filename = quote(f"{alt.name}.xlsx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )


@router.post("/alternatives/{alt_id}/import/excel", response_model=AlternativeOut)
async def import_alternative_excel(
    alt_id: str, file: UploadFile = File(...), db: Session = Depends(get_db)
) -> AlternativeOut:
    alt = _get_alt_or_404(db, alt_id)
    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="上传的 Excel 文件为空")
    base_graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    try:
        updated_graph = import_xlsx_into_graph(raw, base_graph)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Excel 解析失败：{exc}") from exc

    alt.graph_json = updated_graph.model_dump_json()
    db.commit()
    db.refresh(alt)
    return _to_alt_out(alt)


# ---------- Phase 2: Discrete Event Simulation ----------

_SIM_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="vsm-sim")
_SIM_JOBS_LOCK = threading.Lock()
_SIM_JOBS: dict[str, dict[str, Any]] = {}
_SIM_HISTORY_LIMIT = 20


def _prune_old_simulation_runs(db: Session, alt_id: str, keep: int = _SIM_HISTORY_LIMIT) -> None:
    """保留指定方案最近 keep 条仿真历史，避免 SQLite 无限膨胀。"""
    stmt = (
        select(SimulationRun)
        .where(SimulationRun.alternative_id == alt_id)
        .order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
        .offset(keep)
    )
    for old_run in db.scalars(stmt).all():
        db.delete(old_run)


def _prune_sim_jobs_cache() -> None:
    """限制内存中的历史异步任务数不超过 50 个，清理最旧的已完结任务。"""
    if len(_SIM_JOBS) <= 50:
        return
    finished = [
        (j["created_at"], jid)
        for jid, j in _SIM_JOBS.items()
        if j["status"] in {"completed", "cancelled", "failed"}
    ]
    finished.sort()
    for _, jid in finished[: max(0, len(_SIM_JOBS) - 40)]:
        _SIM_JOBS.pop(jid, None)


def _job_to_out(job: dict[str, Any]) -> SimJobOut:
    total = max(1, int(job["total_reps"]))
    comp = int(job["completed_reps"])
    pct = 100.0 if job["status"] == "completed" else round(min(99.0, comp / total * 100.0), 1)
    return SimJobOut(
        job_id=job["job_id"],
        alternative_id=job["alternative_id"],
        status=job["status"],
        completed_reps=comp,
        total_reps=total,
        progress_pct=pct,
        run=job.get("run"),
        error=job.get("error"),
    )


def _run_async_sim_worker(
    job_id: str,
    alt_id: str,
    graph: VsmGraph,
    demand: float,
    avail_sec: float,
    config: SimulationConfigIn,
    products: list[ProductOut],
    daily_sec_override: float | None,
    cal_map: dict[str, float],
) -> None:
    with _SIM_JOBS_LOCK:
        job = _SIM_JOBS.get(job_id)
        if not job:
            return
        cancel_event: threading.Event = job["cancel_event"]
        if cancel_event.is_set() or job["status"] == "cancelled":
            job["status"] = "cancelled"
            return
        job["status"] = "running"

    def _on_progress(done: int, total: int) -> None:
        with _SIM_JOBS_LOCK:
            j = _SIM_JOBS.get(job_id)
            if j:
                j["completed_reps"] = done
                j["total_reps"] = total

    try:
        result = run_discrete_simulation(
            graph=graph,
            customer_demand_per_day=demand,
            available_time_sec_per_day=avail_sec,
            config=config,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=cal_map,
            progress_cb=_on_progress,
            cancel_check=cancel_event.is_set,
        )
        if cancel_event.is_set():
            raise SimulationCancelledError("仿真已取消")

        with get_session_factory()() as db:
            snapshot = ensure_input_snapshot(
                db,
                alt_id,
                graph=graph,
                customer_demand_per_day=demand,
                available_time_sec_per_day=avail_sec,
                config=config,
                products=products,
                shift_calendars=cal_map,
                daily_working_sec_override=daily_sec_override,
            )
            run = SimulationRun(
                alternative_id=alt_id,
                status="completed",
                config_json=config.model_dump_json(),
                result_json=result.model_dump_json(),
                fingerprint=build_sim_fingerprint(
                    graph=graph,
                    customer_demand_per_day=demand,
                    available_time_sec_per_day=avail_sec,
                    config=config,
                    products=products,
                    shift_calendars=cal_map,
                    daily_working_sec_override=daily_sec_override,
                ),
                snapshot_id=snapshot.id,
            )
            db.add(run)
            db.flush()
            _prune_old_simulation_runs(db, alt_id, keep=_SIM_HISTORY_LIMIT)
            prune_orphan_snapshots(db, alt_id)
            db.commit()
            db.refresh(run)
            run_out = _to_sim_run_out(db, run, _alt_graph_hash(db, alt_id))

        with _SIM_JOBS_LOCK:
            j = _SIM_JOBS.get(job_id)
            if j:
                j["completed_reps"] = config.replications
                j["status"] = "completed"
                j["run"] = run_out
                _prune_sim_jobs_cache()
    except SimulationCancelledError:
        with _SIM_JOBS_LOCK:
            j = _SIM_JOBS.get(job_id)
            if j:
                j["status"] = "cancelled"
                _prune_sim_jobs_cache()
    except Exception as exc:
        with _SIM_JOBS_LOCK:
            j = _SIM_JOBS.get(job_id)
            if j:
                j["status"] = "failed"
                j["error"] = f"仿真执行失败：{exc}"
                _prune_sim_jobs_cache()


@router.post("/alternatives/{alt_id}/simulate", response_model=SimulationRunOut, status_code=201)
def simulate_alternative(
    alt_id: str, config: SimulationConfigIn, db: Session = Depends(get_db)
) -> SimulationRunOut:
    alt = _get_alt_or_404(db, alt_id)
    if config.warmup_days >= config.sim_days:
        raise HTTPException(status_code=400, detail="预热天数必须小于总仿真天数")

    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))

    daily_sec_override: float | None = None
    if config.shift_calendar_id:
        cal = db.get(ShiftCalendar, config.shift_calendar_id)
        if cal is None or cal.project_id != proj.id:
            raise HTTPException(status_code=404, detail="指定的班次日历不存在")
        daily_sec_override = _parse_shift_calendar(cal).daily_working_sec

    products = [ProductOut.model_validate(p) for p in proj.products]
    cal_map = _project_cal_map(proj)
    # 整改 A5（P1-06）：工艺参数无效（如工序缺少有效正 CT）时返回 400，而不是 500
    try:
        result = run_discrete_simulation(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            config=config,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=cal_map,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snapshot = ensure_input_snapshot(
        db,
        alt.id,
        graph=graph,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        config=config,
        products=products,
        shift_calendars=cal_map,
        daily_working_sec_override=daily_sec_override,
    )
    run = SimulationRun(
        alternative_id=alt.id,
        status="completed",
        config_json=config.model_dump_json(),
        result_json=result.model_dump_json(),
        fingerprint=build_sim_fingerprint(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            config=config,
            products=products,
            shift_calendars=cal_map,
            daily_working_sec_override=daily_sec_override,
        ),
        snapshot_id=snapshot.id,
    )
    db.add(run)
    db.flush()
    _prune_old_simulation_runs(db, alt.id, keep=_SIM_HISTORY_LIMIT)
    prune_orphan_snapshots(db, alt.id)
    db.commit()
    db.refresh(run)
    return _to_sim_run_out(db, run, _alt_graph_hash(db, alt.id))


@router.post("/alternatives/{alt_id}/simulate/async", response_model=SimJobOut, status_code=202)
def simulate_alternative_async(
    alt_id: str, config: SimulationConfigIn, db: Session = Depends(get_db)
) -> SimJobOut:
    """异步提交离散仿真任务，立即返回 job_id 供前端轮询进度或取消。"""
    alt = _get_alt_or_404(db, alt_id)
    if config.warmup_days >= config.sim_days:
        raise HTTPException(status_code=400, detail="预热天数必须小于总仿真天数")

    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))

    daily_sec_override: float | None = None
    if config.shift_calendar_id:
        cal = db.get(ShiftCalendar, config.shift_calendar_id)
        if cal is None or cal.project_id != proj.id:
            raise HTTPException(status_code=404, detail="指定的班次日历不存在")
        daily_sec_override = _parse_shift_calendar(cal).daily_working_sec

    products = [ProductOut.model_validate(p) for p in proj.products]
    cal_map = _project_cal_map(proj)
    # 整改 A5（P1-06）/ A3（P1-03）：异步任务提交前同步校验工艺参数与预热期，
    # 无效入参直接返回 400，而不是先受理再在工作线程里失败
    try:
        validate_sim_inputs(
            graph=graph,
            config=config,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            shift_calendars=cal_map,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    job_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    job_rec: dict[str, Any] = {
        "job_id": job_id,
        "alternative_id": alt.id,
        "status": "pending",
        "completed_reps": 0,
        "total_reps": config.replications,
        "cancel_event": cancel_event,
        "run": None,
        "error": None,
        "created_at": time.monotonic(),
    }
    with _SIM_JOBS_LOCK:
        _SIM_JOBS[job_id] = job_rec
        out = _job_to_out(job_rec)

    _SIM_EXECUTOR.submit(
        _run_async_sim_worker,
        job_id,
        alt.id,
        graph,
        alt.customer_demand_per_day,
        alt.available_time_sec_per_day,
        config,
        products,
        daily_sec_override,
        cal_map,
    )
    return out


@router.get("/simulations/jobs/{job_id}", response_model=SimJobOut)
def get_simulation_job(job_id: str) -> SimJobOut:
    with _SIM_JOBS_LOCK:
        job = _SIM_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="仿真任务不存在或已过期")
        return _job_to_out(job)


@router.post("/simulations/jobs/{job_id}/cancel", response_model=SimJobOut)
def cancel_simulation_job(job_id: str) -> SimJobOut:
    with _SIM_JOBS_LOCK:
        job = _SIM_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="仿真任务不存在或已过期")
        job["cancel_event"].set()
        if job["status"] == "pending":
            job["status"] = "cancelled"
        return _job_to_out(job)


# ---------- V1.3 T3.2：异步 WIP 控投（CONWIP）扫描实验作业 ----------

# 扫描作业单线程串行执行，避免长时间占用仿真作业线程池
_WIP_SWEEP_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vsm-wip-sweep")
_WIP_SWEEP_JOBS_LOCK = threading.Lock()
_WIP_SWEEP_JOBS: dict[str, dict[str, Any]] = {}
# 整改 B5（P2-03）：待处理（pending / running）扫描作业上限，超限返回 429，避免扫描池被无限占用
WIP_SWEEP_MAX_PENDING = 10
_WIP_SWEEP_ACTIVE_STATUSES = {"pending", "running"}


def _prune_wip_sweep_jobs_cache() -> None:
    """限制内存中的扫描作业数不超过 50 个，清理最旧的已完结作业。"""
    if len(_WIP_SWEEP_JOBS) <= 50:
        return
    finished = [
        (j["created_at"], jid)
        for jid, j in _WIP_SWEEP_JOBS.items()
        if j["status"] in {"completed", "cancelled", "failed"}
    ]
    finished.sort()
    for _, jid in finished[: max(0, len(_WIP_SWEEP_JOBS) - 40)]:
        _WIP_SWEEP_JOBS.pop(jid, None)


def _wip_sweep_job_to_out(job: dict[str, Any]) -> WipSweepJobOut:
    total = int(job["total_runs"])
    comp = int(job["completed_runs"])
    if job["status"] == "completed":
        pct = 100.0
    elif total <= 0:
        pct = 0.0
    else:
        pct = round(min(99.0, comp / total * 100.0), 1)
    return WipSweepJobOut(
        job_id=job["job_id"],
        alternative_id=job["alternative_id"],
        status=job["status"],
        completed_runs=comp,
        total_runs=total,
        progress_pct=pct,
        result=job.get("result"),
        error=job.get("error"),
    )


def _run_wip_sweep_worker(
    job_id: str,
    graph: VsmGraph,
    demand: float,
    avail_sec: float,
    config: SimulationConfigIn,
    products: list[ProductOut],
    daily_sec_override: float | None,
    cal_map: dict[str, float],
    target_service_level_pct: float,
    target_otd_pct: float | None,
    target_final_delivery_rate_pct: float | None,
    backorder_grace_days: float,
    min_backorder_clear_rate_pct: float,
    wip_points: list[int] | None,
) -> None:
    with _WIP_SWEEP_JOBS_LOCK:
        job = _WIP_SWEEP_JOBS.get(job_id)
        if not job:
            return
        cancel_event: threading.Event = job["cancel_event"]
        if cancel_event.is_set() or job["status"] == "cancelled":
            job["status"] = "cancelled"
            return
        job["status"] = "running"

    def _on_progress(done: int, total: int) -> None:
        with _WIP_SWEEP_JOBS_LOCK:
            j = _WIP_SWEEP_JOBS.get(job_id)
            if j:
                j["completed_runs"] = int(done)
                j["total_runs"] = int(total)

    try:
        result = run_wip_sweep_experiment(
            graph=graph,
            customer_demand_per_day=demand,
            available_time_sec_per_day=avail_sec,
            config=config,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=cal_map,
            target_service_level_pct=target_service_level_pct,
            target_otd_pct=target_otd_pct,
            target_final_delivery_rate_pct=target_final_delivery_rate_pct,
            backorder_grace_days=backorder_grace_days,
            min_backorder_clear_rate_pct=min_backorder_clear_rate_pct,
            wip_points=wip_points,
            progress_cb=_on_progress,
            cancel_check=cancel_event.is_set,
        )
        if cancel_event.is_set():
            raise SimulationCancelledError("WIP 扫描已取消")
        with _WIP_SWEEP_JOBS_LOCK:
            j = _WIP_SWEEP_JOBS.get(job_id)
            if j:
                j["result"] = result
                j["completed_runs"] = j["total_runs"]
                j["status"] = "completed"
                _prune_wip_sweep_jobs_cache()
    except SimulationCancelledError:
        with _WIP_SWEEP_JOBS_LOCK:
            j = _WIP_SWEEP_JOBS.get(job_id)
            if j:
                j["status"] = "cancelled"
                _prune_wip_sweep_jobs_cache()
    except Exception as exc:
        with _WIP_SWEEP_JOBS_LOCK:
            j = _WIP_SWEEP_JOBS.get(job_id)
            if j:
                j["status"] = "failed"
                j["error"] = f"WIP 扫描执行失败：{exc}"
                _prune_wip_sweep_jobs_cache()


@router.post("/alternatives/{alt_id}/wip-sweep/jobs", response_model=WipSweepJobOut, status_code=202)
def start_wip_sweep_job(
    alt_id: str, payload: WipSweepRequest, db: Session = Depends(get_db)
) -> WipSweepJobOut:
    """异步提交 WIP 控投扫描实验，立即返回 job_id 供前端轮询进度或取消。"""
    alt = _get_alt_or_404(db, alt_id)
    config = payload.sim_config
    try:
        validate_wip_sweep_sim_config(config)
        validate_wip_sweep_backorder_target(
            config, payload.target_final_delivery_rate_pct, payload.backorder_grace_days
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))

    daily_sec_override: float | None = None
    if config.shift_calendar_id:
        cal = db.get(ShiftCalendar, config.shift_calendar_id)
        if cal is None or cal.project_id != proj.id:
            raise HTTPException(status_code=404, detail="指定的班次日历不存在")
        daily_sec_override = _parse_shift_calendar(cal).daily_working_sec

    products = [ProductOut.model_validate(p) for p in proj.products]
    cal_map = _project_cal_map(proj)
    # 整改 A5（P1-06）/ A3（P1-03）：扫描作业提交前同步校验工艺参数与预热期，无效入参直接返回 400
    try:
        validate_sim_inputs(
            graph=graph,
            config=config,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            shift_calendars=cal_map,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    job_id = str(uuid.uuid4())
    cancel_event = threading.Event()
    job_rec: dict[str, Any] = {
        "job_id": job_id,
        "alternative_id": alt.id,
        "status": "pending",
        "completed_runs": 0,
        "total_runs": 0,
        "cancel_event": cancel_event,
        "result": None,
        "error": None,
        "created_at": time.monotonic(),
    }
    with _WIP_SWEEP_JOBS_LOCK:
        # 整改 B5（P2-03）：排队上限检查与插入必须在同一持锁区间内原子完成
        active = sum(
            1 for j in _WIP_SWEEP_JOBS.values() if j.get("status") in _WIP_SWEEP_ACTIVE_STATUSES
        )
        if active >= WIP_SWEEP_MAX_PENDING:
            raise HTTPException(
                status_code=429,
                detail=(
                    f"扫描任务排队已满（上限 {WIP_SWEEP_MAX_PENDING} 个待处理任务），"
                    "请等待现有任务完成或取消后再提交"
                ),
            )
        _WIP_SWEEP_JOBS[job_id] = job_rec
        out = _wip_sweep_job_to_out(job_rec)

    _WIP_SWEEP_EXECUTOR.submit(
        _run_wip_sweep_worker,
        job_id,
        graph,
        alt.customer_demand_per_day,
        alt.available_time_sec_per_day,
        config,
        products,
        daily_sec_override,
        cal_map,
        payload.target_service_level_pct,
        payload.target_otd_pct,
        payload.target_final_delivery_rate_pct,
        payload.backorder_grace_days,
        payload.min_backorder_clear_rate_pct,
        payload.wip_points,
    )
    return out


@router.get("/wip-sweep-jobs/{job_id}", response_model=WipSweepJobOut)
def get_wip_sweep_job(job_id: str) -> WipSweepJobOut:
    with _WIP_SWEEP_JOBS_LOCK:
        job = _WIP_SWEEP_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="WIP 扫描任务不存在或已过期")
        return _wip_sweep_job_to_out(job)


@router.post("/wip-sweep-jobs/{job_id}/cancel", response_model=WipSweepJobOut)
def cancel_wip_sweep_job(job_id: str) -> WipSweepJobOut:
    with _WIP_SWEEP_JOBS_LOCK:
        job = _WIP_SWEEP_JOBS.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="WIP 扫描任务不存在或已过期")
        job["cancel_event"].set()
        if job["status"] == "pending":
            job["status"] = "cancelled"
        return _wip_sweep_job_to_out(job)


@router.post(
    "/alternatives/{alt_id}/wip-sweep/apply-candidate",
    response_model=AlternativeOut,
    status_code=201,
)
def apply_wip_sweep_candidate(
    alt_id: str, payload: WipSweepApplyRequest, db: Session = Depends(get_db)
) -> AlternativeOut:
    """克隆方案并写入推荐 CONWIP 上限建议（方案描述 + 制造边界内看板/缓冲的建议属性）。"""
    src = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, src.project_id)
    graph = VsmGraph.model_validate(json.loads(src.graph_json))

    cap = int(payload.recommended_wip_cap)
    note = (payload.description or "").strip() or (
        f"复制自：{src.name}；WIP 控投实验建议制造边界在制品上限 {cap} 件（CONWIP 通行卡）"
    )
    boundary_buffers = set(manufacturing_boundary_buffer_ids(graph))
    for node in graph.nodes:
        if node.id in boundary_buffers:
            node.data = {
                **(node.data or {}),
                "wipCapSuggestion": {"wipCapUnits": cap, "note": note},
            }

    next_idx = max((a.sort_index for a in proj.alternatives), default=-1) + 1
    cloned = Alternative(
        project_id=src.project_id,
        name=payload.name,
        description=note,
        is_main=False,
        sort_index=next_idx,
        customer_demand_per_day=src.customer_demand_per_day,
        available_time_sec_per_day=src.available_time_sec_per_day,
        graph_json=graph.model_dump_json(),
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
    _copy_alternative_evidences(db, src.id, cloned.id)
    proj.updated_at = _utcnow()
    db.commit()
    db.refresh(cloned)
    return _to_alt_out(cloned)


@router.get("/alternatives/{alt_id}/simulations", response_model=list[SimulationRunOut])
def list_alternative_simulations(alt_id: str, db: Session = Depends(get_db)) -> list[SimulationRunOut]:
    _get_alt_or_404(db, alt_id)
    stmt = (
        select(SimulationRun)
        .where(SimulationRun.alternative_id == alt_id)
        .order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
        .limit(_SIM_HISTORY_LIMIT)
    )
    runs = list(db.scalars(stmt).all())
    current_hash = _alt_graph_hash(db, alt_id)
    return [_to_sim_run_out(db, r, current_hash) for r in runs]


@router.get("/simulations/{run_id}", response_model=SimulationRunOut)
def get_simulation_run(run_id: str, db: Session = Depends(get_db)) -> SimulationRunOut:
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="仿真记录不存在")
    return _to_sim_run_out(db, run, _alt_graph_hash(db, run.alternative_id))


@router.delete("/simulations/{run_id}", status_code=204)
def delete_simulation_run(run_id: str, db: Session = Depends(get_db)) -> Response:
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="仿真记录不存在")
    alt_id = run.alternative_id
    db.delete(run)
    db.flush()
    prune_orphan_snapshots(db, alt_id)
    db.commit()
    return Response(status_code=204)


# ---------- B 档可追溯性：输入快照查看与按当时输入重跑 ----------


def _snapshot_to_out(db: Session, snap: InputSnapshot) -> InputSnapshotOut:
    current_hash = _alt_graph_hash(db, snap.alternative_id)
    return InputSnapshotOut(
        id=snap.id,
        alternative_id=snap.alternative_id,
        input_hash=snap.input_hash,
        graph_hash=snap.graph_hash,
        node_count=snap.node_count,
        edge_count=snap.edge_count,
        product_count=snap.product_count,
        customer_demand_per_day=snap.customer_demand_per_day,
        available_time_sec_per_day=snap.available_time_sec_per_day,
        daily_working_sec_override=snap.daily_working_sec_override,
        config=json.loads(snap.config_json or "{}"),
        products=[
            ProductOut.model_validate(p)
            for p in json.loads(snap.products_json or "[]")
            if isinstance(p, dict)
        ],
        shift_calendars={
            str(k): float(v) for k, v in json.loads(snap.shift_calendars_json or "{}").items()
        },
        graph=VsmGraph.model_validate(json.loads(snap.graph_json or "{}")),
        created_at=snap.created_at,
        graph_changed=(current_hash is not None and current_hash != snap.graph_hash),
    )


@router.get("/input-snapshots/{snapshot_id}", response_model=InputSnapshotOut)
def get_input_snapshot(snapshot_id: str, db: Session = Depends(get_db)) -> InputSnapshotOut:
    """返回输入快照详情（含当时图谱/产品/班次/配置），用于"查看当时图谱"与重跑前核对。"""
    snap = db.get(InputSnapshot, snapshot_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="输入快照不存在")
    return _snapshot_to_out(db, snap)


@router.post("/simulations/{run_id}/rerun", response_model=SimulationRunOut, status_code=201)
def rerun_simulation_from_snapshot(run_id: str, db: Session = Depends(get_db)) -> SimulationRunOut:
    """按该记录当时的输入快照原样重跑仿真（不依赖当前画布），新结果仍绑定同一快照。"""
    run = db.get(SimulationRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="仿真记录不存在")
    if not run.snapshot_id:
        raise HTTPException(status_code=400, detail="该记录没有输入快照，无法按当时输入重跑")
    snap = db.get(InputSnapshot, run.snapshot_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="输入快照不存在")

    # 整改 A3（P1-03）：历史快照若带「预热 ≥ 总天数」等已不满足当前校验规则的配置，
    # 明确返回 400，而不是抛出未处理的校验异常
    try:
        inputs = snapshot_inputs(snap)
    except ValidationError as exc:
        raise HTTPException(status_code=400, detail=f"快照中的仿真配置已不满足当前校验规则：{exc}") from exc
    cfg: SimulationConfigIn = inputs["config"]
    if cfg.warmup_days >= cfg.sim_days:
        raise HTTPException(status_code=400, detail="快照中的预热天数必须小于总仿真天数")

    # 整改 A5（P1-06）：工艺参数无效（如工序缺少有效正 CT）时返回 400，而不是 500
    try:
        result = run_discrete_simulation(
            graph=inputs["graph"],
            customer_demand_per_day=inputs["customer_demand_per_day"],
            available_time_sec_per_day=inputs["available_time_sec_per_day"],
            config=cfg,
            products=inputs["products"],
            daily_working_sec_override=inputs["daily_working_sec_override"],
            shift_calendars=inputs["shift_calendars"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    new_run = SimulationRun(
        alternative_id=run.alternative_id,
        status="completed",
        config_json=cfg.model_dump_json(),
        result_json=result.model_dump_json(),
        fingerprint=build_sim_fingerprint(
            graph=inputs["graph"],
            customer_demand_per_day=inputs["customer_demand_per_day"],
            available_time_sec_per_day=inputs["available_time_sec_per_day"],
            config=cfg,
            products=inputs["products"],
            shift_calendars=inputs["shift_calendars"],
            daily_working_sec_override=inputs["daily_working_sec_override"],
        ),
        snapshot_id=snap.id,
    )
    db.add(new_run)
    db.flush()
    _prune_old_simulation_runs(db, run.alternative_id, keep=_SIM_HISTORY_LIMIT)
    db.commit()
    db.refresh(new_run)
    return _to_sim_run_out(db, new_run, _alt_graph_hash(db, new_run.alternative_id))


# ---------- Phase 3.1: VSM 4.0 Information Flow Diagram ----------


@router.get("/alternatives/{alt_id}/vsm4", response_model=Vsm4DiagramOut)
def get_vsm4_diagram(alt_id: str, db: Session = Depends(get_db)) -> Vsm4DiagramOut:
    alt = _get_alt_or_404(db, alt_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    row = db.scalar(
        select(InformationFlowModel).where(InformationFlowModel.alternative_id == alt_id)
    )
    existing = Vsm4DiagramModel.model_validate(json.loads(row.model_json)) if row else None
    out = sync_and_score_vsm4(
        alternative_id=alt.id,
        graph=graph,
        demand=alt.customer_demand_per_day,
        existing_model=existing,
        is_main_baseline=alt.is_main,
    )
    return out


@router.put("/alternatives/{alt_id}/vsm4", response_model=Vsm4DiagramOut)
def update_vsm4_diagram(
    alt_id: str, payload: Vsm4DiagramModel, db: Session = Depends(get_db)
) -> Vsm4DiagramOut:
    alt = _get_alt_or_404(db, alt_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    out = sync_and_score_vsm4(
        alternative_id=alt.id,
        graph=graph,
        demand=alt.customer_demand_per_day,
        existing_model=payload,
        is_main_baseline=alt.is_main,
    )
    row = db.scalar(
        select(InformationFlowModel).where(InformationFlowModel.alternative_id == alt_id)
    )
    if row is None:
        row = InformationFlowModel(
            alternative_id=alt.id,
            model_json=out.model.model_dump_json(),
            digital_score=out.summary.digital_maturity_pct,
        )
        db.add(row)
    else:
        row.model_json = out.model.model_dump_json()
        row.digital_score = out.summary.digital_maturity_pct
    db.commit()
    return out


# ---------- Phase 3.3: Supply Chain Resilience Analysis ----------


def _to_resilience_out(
    db: Session, sc: ResilienceScenario, current_graph_hash: str | None = None
) -> ResilienceScenarioOut:
    raw = json.loads(sc.result_json)
    return ResilienceScenarioOut(
        id=sc.id,
        alternative_id=sc.alternative_id,
        name=sc.name,
        disruption=DisruptionSpec(
            disruption_type=sc.disruption_type,  # type: ignore[arg-type]
            target_node_id=sc.target_node_id,
            start_day=float(raw.get("start_day", 4.0)),
            duration_days=sc.duration_hours / 24.0,
            severity=sc.severity,
        ),
        result=_load_stored_resilience_result(raw["result"] if "result" in raw else raw),
        snapshot=_snapshot_brief(db, sc.snapshot_id, current_graph_hash),
    )


@router.post("/alternatives/{alt_id}/resilience", response_model=ResilienceScenarioOut, status_code=201)
def create_resilience_scenario(
    alt_id: str, payload: ResilienceRequest, db: Session = Depends(get_db)
) -> ResilienceScenarioOut:
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))

    try:
        validate_disruption_target(graph, payload.disruption)
        validate_resilience_request(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    daily_sec_override: float | None = None
    if payload.shift_calendar_id:
        cal = db.get(ShiftCalendar, payload.shift_calendar_id)
        if cal is None or cal.project_id != proj.id:
            raise HTTPException(status_code=404, detail="指定的班次日历不存在")
        daily_sec_override = _parse_shift_calendar(cal).daily_working_sec

    products = [ProductOut.model_validate(p) for p in proj.products]
    cal_map = _project_cal_map(proj)
    # 整改 A5（P1-06）/ A3（P1-03）：工艺参数或预热期无效时返回 400，而不是 500
    try:
        result = run_resilience_analysis(
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            request=payload,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=cal_map,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    snapshot = ensure_input_snapshot(
        db,
        alt.id,
        graph=graph,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        config=payload,
        products=products,
        shift_calendars=cal_map,
        daily_working_sec_override=daily_sec_override,
    )
    sc = ResilienceScenario(
        alternative_id=alt.id,
        name=payload.name,
        disruption_type=payload.disruption.disruption_type,
        target_node_id=payload.disruption.target_node_id,
        duration_hours=payload.disruption.duration_days * 24.0,
        severity=payload.disruption.severity,
        result_json=json.dumps(
            {"start_day": payload.disruption.start_day, "result": result.model_dump()},
            ensure_ascii=False,
        ),
        request_json=payload.model_dump_json(),
        snapshot_id=snapshot.id,
    )
    db.add(sc)
    db.commit()
    db.refresh(sc)
    return _to_resilience_out(db, sc, _alt_graph_hash(db, alt.id))


@router.post("/alternatives/{alt_id}/resilience/compare-strategies", response_model=ResilienceCompareResponse)
def compare_resilience_strategies_endpoint(
    alt_id: str, payload: ResilienceCompareRequest, db: Session = Depends(get_db)
) -> ResilienceCompareResponse:
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))

    try:
        validate_disruption_target(graph, payload.disruption)
        validate_resilience_request(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    daily_sec_override: float | None = None
    if payload.shift_calendar_id:
        cal = db.get(ShiftCalendar, payload.shift_calendar_id)
        if cal is None or cal.project_id != proj.id:
            raise HTTPException(status_code=404, detail="指定的班次日历不存在")
        daily_sec_override = _parse_shift_calendar(cal).daily_working_sec

    products = [ProductOut.model_validate(p) for p in proj.products]
    # 整改 A5（P1-06）/ A3（P1-03）：工艺参数或预热期无效时返回 400，而不是 500
    try:
        return compare_resilience_strategies(
            alternative_id=alt.id,
            graph=graph,
            customer_demand_per_day=alt.customer_demand_per_day,
            available_time_sec_per_day=alt.available_time_sec_per_day,
            request=payload,
            products=products,
            daily_working_sec_override=daily_sec_override,
            shift_calendars=_project_cal_map(proj),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/alternatives/{alt_id}/resilience", response_model=list[ResilienceScenarioOut])
def list_resilience_scenarios(
    alt_id: str, db: Session = Depends(get_db)
) -> list[ResilienceScenarioOut]:
    _get_alt_or_404(db, alt_id)
    stmt = (
        select(ResilienceScenario)
        .where(ResilienceScenario.alternative_id == alt_id)
        .order_by(ResilienceScenario.id.desc())
        .limit(20)
    )
    current_hash = _alt_graph_hash(db, alt_id)
    return [_to_resilience_out(db, s, current_hash) for s in db.scalars(stmt).all()]


@router.delete("/resilience/{scenario_id}", status_code=204)
def delete_resilience_scenario(scenario_id: str, db: Session = Depends(get_db)) -> Response:
    sc = db.get(ResilienceScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=404, detail="韧性情景不存在")
    alt_id = sc.alternative_id
    db.delete(sc)
    db.flush()
    prune_orphan_snapshots(db, alt_id)
    db.commit()
    return Response(status_code=204)


@router.post("/resilience/{scenario_id}/rerun", response_model=ResilienceScenarioOut, status_code=201)
def rerun_resilience_from_snapshot(
    scenario_id: str, db: Session = Depends(get_db)
) -> ResilienceScenarioOut:
    """按该情景当时的输入快照与请求参数重跑韧性分析（不依赖当前画布）。"""
    sc = db.get(ResilienceScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=404, detail="韧性情景不存在")
    if not sc.snapshot_id:
        raise HTTPException(status_code=400, detail="该情景没有输入快照，无法按当时输入重跑")
    snap = db.get(InputSnapshot, sc.snapshot_id)
    if snap is None:
        raise HTTPException(status_code=404, detail="输入快照不存在")

    req_raw = sc.request_json or snap.config_json
    try:
        payload = ResilienceRequest.model_validate(json.loads(req_raw or "{}"))
    except (ValidationError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=400, detail=f"情景请求参数解析失败：{exc}") from exc

    inputs = snapshot_inputs(snap, config_model=ResilienceRequest)
    graph: VsmGraph = inputs["graph"]
    try:
        validate_disruption_target(graph, payload.disruption)
        validate_resilience_request(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # 整改 A5（P1-06）/ A3（P1-03）：工艺参数或预热期无效时返回 400，而不是 500
    try:
        result = run_resilience_analysis(
            graph=graph,
            customer_demand_per_day=inputs["customer_demand_per_day"],
            available_time_sec_per_day=inputs["available_time_sec_per_day"],
            request=payload,
            products=inputs["products"],
            daily_working_sec_override=inputs["daily_working_sec_override"],
            shift_calendars=inputs["shift_calendars"],
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    new_sc = ResilienceScenario(
        alternative_id=sc.alternative_id,
        name=f"{sc.name}（按快照重跑）"[:200],
        disruption_type=payload.disruption.disruption_type,
        target_node_id=payload.disruption.target_node_id,
        duration_hours=payload.disruption.duration_days * 24.0,
        severity=payload.disruption.severity,
        result_json=json.dumps(
            {"start_day": payload.disruption.start_day, "result": result.model_dump()},
            ensure_ascii=False,
        ),
        request_json=payload.model_dump_json(),
        snapshot_id=snap.id,
    )
    db.add(new_sc)
    db.commit()
    db.refresh(new_sc)
    return _to_resilience_out(db, new_sc, _alt_graph_hash(db, new_sc.alternative_id))


# ---------- Field Capture PWA Import, Evidence & Verification Checklist ----------


def _to_evidence_out(ev: FieldEvidence) -> FieldEvidenceOut:
    return FieldEvidenceOut(
        id=ev.id,
        alternative_id=ev.alternative_id,
        node_id=ev.node_id,
        kind="audio" if ev.kind == "audio" else "photo",
        filename=ev.filename,
        mime_type=ev.mime_type,
        size_bytes=ev.size_bytes,
        duration_sec=ev.duration_sec,
        note=ev.note,
        url=f"/api/evidence/{ev.id}/file",
        created_at=ev.created_at,
    )


def _guess_extension(filename: str, mime_type: str, kind: str) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext and len(ext) <= 10 and ext.startswith(".") and ext[1:].isalnum():
        return ext
    guessed = mimetypes.guess_extension(mime_type or "")
    if guessed:
        return guessed
    return ".webm" if kind == "audio" else ".jpg"


def _cleanup_alternative_evidences_dir(alt_id: str) -> None:
    root = get_evidence_root().resolve()
    target = (root / alt_id).resolve()
    if target.is_relative_to(root) and target != root and target.exists():
        shutil.rmtree(target, ignore_errors=True)


def _copy_alternative_evidences(db: Session, src_alt_id: str, dst_alt_id: str) -> None:
    rows = db.scalars(
        select(FieldEvidence).where(FieldEvidence.alternative_id == src_alt_id)
    ).all()
    if not rows:
        return
    root = get_evidence_root().resolve()
    dst_dir = (root / dst_alt_id).resolve()
    if not dst_dir.is_relative_to(root):
        return
    dst_dir.mkdir(parents=True, exist_ok=True)
    for ev in rows:
        new_id = str(uuid.uuid4())
        ext = _guess_extension(ev.filename, ev.mime_type, ev.kind)
        dst_rel = f"{dst_alt_id}/{new_id}{ext}"
        src_path = (root / ev.storage_relpath).resolve()
        dst_path = (root / dst_rel).resolve()
        if src_path.is_relative_to(root) and dst_path.is_relative_to(root) and src_path.is_file():
            shutil.copy2(src_path, dst_path)
        db.add(
            FieldEvidence(
                id=new_id,
                alternative_id=dst_alt_id,
                node_id=ev.node_id,
                kind=ev.kind,
                filename=ev.filename,
                mime_type=ev.mime_type,
                storage_relpath=dst_rel,
                size_bytes=ev.size_bytes,
                duration_sec=ev.duration_sec,
                note=ev.note,
            )
        )


@router.post("/field-capture/import", response_model=FieldImportResponse, status_code=201)
async def import_field_capture(
    file: UploadFile = File(...),
    project_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> FieldImportResponse:
    """导入手机离线 PWA 现场采集包（.vsmfield.zip / .vsmfield.json），生成现状草图骨架与挂载证据。"""
    raw = await file.read()
    try:
        payload, media_map = parse_field_capture_bytes(raw, file.filename or "capture.vsmfield.zip")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    graph, card_to_node = build_skeleton_graph(payload)
    title_clean = payload.title.strip() or "现场采集调研"
    desc_parts = ["[现场草图] 来自移动端现场采集包"]
    if payload.factoryName.strip():
        desc_parts.append(f"工厂：{payload.factoryName.strip()}")
    if payload.productFamily.strip():
        desc_parts.append(f"产品族：{payload.productFamily.strip()}")
    if payload.globalNotes.strip():
        desc_parts.append(payload.globalNotes.strip())
    alt_desc = " · ".join(desc_parts)

    if project_id:
        proj = _get_project_or_404(db, project_id)
        is_main = len(proj.alternatives) == 0
        next_idx = max((a.sort_index for a in proj.alternatives), default=-1) + 1
        alt_name = f"现场草图 - {title_clean}"
    else:
        proj = Project(
            name=title_clean,
            description=alt_desc,
            customer_demand_per_day=400.0,
            available_time_sec_per_day=28800.0,
        )
        db.add(proj)
        db.flush()
        ensure_default_shift_calendars(db, proj.id)
        is_main = True
        next_idx = 0
        alt_name = "现状草图 (现场导入)"

    alt = Alternative(
        project_id=proj.id,
        name=alt_name,
        description=alt_desc,
        is_main=is_main,
        sort_index=next_idx,
        customer_demand_per_day=proj.customer_demand_per_day,
        available_time_sec_per_day=proj.available_time_sec_per_day,
        graph_json=graph.model_dump_json(),
    )
    db.add(alt)
    db.flush()

    root = get_evidence_root().resolve()
    alt_dir = (root / alt.id).resolve()
    alt_dir.mkdir(parents=True, exist_ok=True)

    saved_evidences: list[FieldEvidence] = []
    imported_photos = 0
    imported_audios = 0
    for card in payload.cards:
        node_id = card_to_node.get(card.id)
        if not node_id:
            continue
        for att in card.attachments:
            blob = media_map.get(att.id)
            if not blob:
                continue
            ev_id = str(uuid.uuid4())
            ext = _guess_extension(att.name, att.mimeType, att.kind)
            relpath = f"{alt.id}/{ev_id}{ext}"
            target_file = (root / relpath).resolve()
            if not target_file.is_relative_to(root):
                continue
            target_file.write_bytes(blob)
            ev = FieldEvidence(
                id=ev_id,
                alternative_id=alt.id,
                node_id=node_id,
                kind=att.kind,
                filename=att.name or f"{att.kind}{ext}",
                mime_type=att.mimeType or ("audio/webm" if att.kind == "audio" else "image/jpeg"),
                storage_relpath=relpath,
                size_bytes=len(blob),
                duration_sec=att.durationSec,
                note=card.notes.strip(),
            )
            db.add(ev)
            saved_evidences.append(ev)
            if att.kind == "photo":
                imported_photos += 1
            else:
                imported_audios += 1

    proj.updated_at = _utcnow()
    db.commit()
    db.refresh(alt)
    checklist = build_verification_checklist(alt, graph, saved_evidences)
    return FieldImportResponse(
        project_id=proj.id,
        alternative=_to_alt_out(alt),
        imported_cards=len(payload.cards),
        imported_photos=imported_photos,
        imported_audios=imported_audios,
        checklist=checklist,
    )


@router.get("/alternatives/{alt_id}/evidence", response_model=list[FieldEvidenceOut])
def list_alternative_evidence(
    alt_id: str,
    node_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[FieldEvidenceOut]:
    _get_alt_or_404(db, alt_id)
    stmt = select(FieldEvidence).where(FieldEvidence.alternative_id == alt_id)
    if node_id:
        stmt = stmt.where(FieldEvidence.node_id == node_id)
    stmt = stmt.order_by(FieldEvidence.created_at.asc(), FieldEvidence.id.asc())
    return [_to_evidence_out(ev) for ev in db.scalars(stmt).all()]


@router.get("/evidence/{evidence_id}/file")
def download_evidence_file(evidence_id: str, db: Session = Depends(get_db)) -> FileResponse:
    ev = db.get(FieldEvidence, evidence_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="现场证据不存在")
    root = get_evidence_root().resolve()
    file_path = (root / ev.storage_relpath).resolve()
    if not file_path.is_relative_to(root) or not file_path.is_file():
        raise HTTPException(status_code=404, detail="证据文件不存在或已被清理")
    return FileResponse(
        path=file_path,
        media_type=ev.mime_type or "application/octet-stream",
        filename=ev.filename,
    )


@router.delete("/evidence/{evidence_id}", status_code=204)
def delete_evidence(evidence_id: str, db: Session = Depends(get_db)) -> Response:
    ev = db.get(FieldEvidence, evidence_id)
    if ev is None:
        raise HTTPException(status_code=404, detail="现场证据不存在")
    root = get_evidence_root().resolve()
    file_path = (root / ev.storage_relpath).resolve()
    db.delete(ev)
    db.commit()
    if file_path.is_relative_to(root) and file_path.is_file():
        file_path.unlink(missing_ok=True)
    return Response(status_code=204)


@router.get(
    "/alternatives/{alt_id}/verification-checklist",
    response_model=VerificationChecklistOut,
)
def get_alternative_verification_checklist(
    alt_id: str, db: Session = Depends(get_db)
) -> VerificationChecklistOut:
    alt = _get_alt_or_404(db, alt_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    evidences = list(
        db.scalars(select(FieldEvidence).where(FieldEvidence.alternative_id == alt_id)).all()
    )
    return build_verification_checklist(alt, graph, evidences)


@router.get("/alternatives/{alt_id}/verification-checklist/xlsx")
def export_alternative_verification_xlsx(
    alt_id: str, db: Session = Depends(get_db)
) -> Response:
    alt = _get_alt_or_404(db, alt_id)
    proj = _get_project_or_404(db, alt.project_id)
    graph = VsmGraph.model_validate(json.loads(alt.graph_json))
    evidences = list(
        db.scalars(select(FieldEvidence).where(FieldEvidence.alternative_id == alt_id)).all()
    )
    checklist = build_verification_checklist(alt, graph, evidences)
    kpis = calculate_vsm_kpis(
        graph=graph,
        customer_demand_per_day=alt.customer_demand_per_day,
        available_time_sec_per_day=alt.available_time_sec_per_day,
        shift_calendars=_project_cal_map(proj),
        products=[ProductOut.model_validate(p) for p in proj.products],
    )
    content = export_verification_xlsx(alt, graph, checklist, kpis)
    filename = quote(f"{alt.name}-工厂待核实补录表.xlsx")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"},
    )
