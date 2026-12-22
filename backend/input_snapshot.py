"""仿真/韧性分析的输入快照（B 档可追溯性）。

历史结果只保存配置、结果与指纹，指纹把整张图谱哈希进去但不可还原，因此改图之后旧结果仍会和
当前画布并列出现，用户无法确认"这条结果基于哪一版输入"。这里把一次运行当时的全部输入
（图谱 / 产品 / 班次日历 / 需求 / 工时 / 仿真配置）落库，按 ``alternative_id + input_hash``
去重存一份，从而支持：

* 在历史列表里展示"本结果基于何版本输入"（含是否已与当前画布不同）；
* 查看当时图谱（只读预览）；
* 按当时输入原样重跑（不依赖当前画布）。

注意：``input_hash`` 不含仿真引擎版本（那是 ``sim_cache`` 的缓存指纹职责），因此同一份输入在
引擎口径升级后仍复用同一快照；重跑结果是否可复用仍由 ``build_sim_fingerprint`` 判断。
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import InputSnapshot, ResilienceScenario, SimulationRun
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph


def canonical_json(payload: Any) -> str:
    """生成稳定序列化文本（键排序、无多余空白），用于哈希与存储。"""
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def compute_graph_hash(graph_payload: Any) -> str:
    """对规范化后的图谱结构生成稳定哈希，用于判断"当前画布是否已与快照不同"。"""
    return hashlib.sha256(canonical_json(graph_payload).encode("utf-8")).hexdigest()[:32]


def graph_hash_from_raw(raw: Any) -> str:
    """从方案里保存的 graph_json（字符串或字典）计算与快照同口径的图谱哈希。"""
    payload = json.loads(raw) if isinstance(raw, str) else raw
    return compute_graph_hash(VsmGraph.model_validate(payload).model_dump(mode="json"))


def build_input_payload(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    config: BaseModel,
    products: list[ProductOut] | None = None,
    shift_calendars: dict[str, float] | None = None,
    daily_working_sec_override: float | None = None,
) -> dict[str, Any]:
    """构造一次运行的规范化输入载荷（字段口径与 ``build_sim_fingerprint`` 保持一致）。

    ``config`` 为运行时实际使用的配置对象：仿真传 ``SimulationConfigIn``，韧性传 ``ResilienceRequest``。
    """
    return {
        "graph": graph.model_dump(mode="json"),
        "demand": round(float(customer_demand_per_day), 6),
        "avail_sec": round(float(available_time_sec_per_day), 6),
        "config": config.model_dump(mode="json"),
        "products": sorted(
            (
                {
                    "id": p.id,
                    "name": p.name,
                    "sku_code": p.sku_code,
                    "daily_demand": round(float(p.daily_demand), 6),
                    "mix_ratio": round(float(p.mix_ratio), 6),
                }
                for p in (products or [])
            ),
            key=lambda row: (row["id"], row["name"], row["sku_code"]),
        ),
        "shift_calendars": {
            str(k): round(float(v), 6) for k, v in sorted((shift_calendars or {}).items())
        },
        "daily_working_sec_override": (
            None if daily_working_sec_override is None else round(float(daily_working_sec_override), 6)
        ),
    }


def compute_input_hashes(payload: dict[str, Any]) -> tuple[str, str]:
    """返回 ``(input_hash, graph_hash)``。"""
    input_hash = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:32]
    return input_hash, compute_graph_hash(payload["graph"])


def ensure_input_snapshot(
    db: Session,
    alternative_id: str,
    *,
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    config: BaseModel,
    products: list[ProductOut] | None = None,
    shift_calendars: dict[str, float] | None = None,
    daily_working_sec_override: float | None = None,
) -> InputSnapshot:
    """按方案 + input_hash 去重保存输入快照，返回已存在的或新建的快照。"""
    payload = build_input_payload(
        graph=graph,
        customer_demand_per_day=customer_demand_per_day,
        available_time_sec_per_day=available_time_sec_per_day,
        config=config,
        products=products,
        shift_calendars=shift_calendars,
        daily_working_sec_override=daily_working_sec_override,
    )
    input_hash, graph_hash = compute_input_hashes(payload)

    existing = db.scalar(
        select(InputSnapshot).where(
            InputSnapshot.alternative_id == alternative_id,
            InputSnapshot.input_hash == input_hash,
        )
    )
    if existing is not None:
        return existing

    snapshot = InputSnapshot(
        alternative_id=alternative_id,
        input_hash=input_hash,
        graph_hash=graph_hash,
        graph_json=canonical_json(payload["graph"]),
        products_json=json.dumps([p.model_dump(mode="json") for p in (products or [])], ensure_ascii=False),
        shift_calendars_json=canonical_json(payload["shift_calendars"]),
        config_json=canonical_json(payload["config"]),
        customer_demand_per_day=float(customer_demand_per_day),
        available_time_sec_per_day=float(available_time_sec_per_day),
        daily_working_sec_override=daily_working_sec_override,
        node_count=len(graph.nodes),
        edge_count=len(graph.edges),
        product_count=len(products or []),
    )
    db.add(snapshot)
    db.flush()
    return snapshot


def snapshot_inputs(
    snapshot: InputSnapshot, config_model: type[BaseModel] = SimulationConfigIn
) -> dict[str, Any]:
    """把快照还原成 ``run_discrete_simulation`` / ``run_resilience_analysis`` 可直接使用的输入。

    ``config_model`` 指定把快照里的配置解析成哪种模型（仿真默认 ``SimulationConfigIn``）。
    """
    return {
        "graph": VsmGraph.model_validate(json.loads(snapshot.graph_json or "{}")),
        "products": [
            ProductOut.model_validate(p)
            for p in json.loads(snapshot.products_json or "[]")
            if isinstance(p, dict)
        ],
        "shift_calendars": {
            str(k): float(v) for k, v in json.loads(snapshot.shift_calendars_json or "{}").items()
        },
        "config": config_model.model_validate(json.loads(snapshot.config_json or "{}")),
        "customer_demand_per_day": snapshot.customer_demand_per_day,
        "available_time_sec_per_day": snapshot.available_time_sec_per_day,
        "daily_working_sec_override": snapshot.daily_working_sec_override,
    }


def prune_orphan_snapshots(db: Session, alternative_id: str, keep: int = 20) -> int:
    """清理既无仿真也无韧性情景引用、且超出保留条数的旧快照，返回删除条数。"""
    rows = list(
        db.scalars(
            select(InputSnapshot)
            .where(InputSnapshot.alternative_id == alternative_id)
            .order_by(InputSnapshot.created_at.desc(), InputSnapshot.id.desc())
        ).all()
    )
    if len(rows) <= keep:
        return 0

    referenced = {
        sid
        for sid in db.scalars(
            select(SimulationRun.snapshot_id).where(SimulationRun.alternative_id == alternative_id)
        ).all()
        if sid
    }
    referenced |= {
        sid
        for sid in db.scalars(
            select(ResilienceScenario.snapshot_id).where(
                ResilienceScenario.alternative_id == alternative_id
            )
        ).all()
        if sid
    }

    removed = 0
    for snapshot in rows[keep:]:
        if snapshot.id in referenced:
            continue
        db.delete(snapshot)
        removed += 1
    if removed:
        db.flush()
    return removed
