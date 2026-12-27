"""仿真结果缓存指纹。

`compare-simulations` 等场景在 `use_latest_saved=True` 时需要判断"已存仿真是否仍对应当前输入"。
仅按 `created_at desc` 取最近一条会复用改图、改产品、改班次或改仿真配置之前的旧结果，
因此这里对全部仿真输入做规范化哈希，只有指纹一致的历史结果才允许复用。
"""

from __future__ import annotations

import hashlib
import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.models import SimulationRun
from backend.schemas import ProductOut, SimulationConfigIn, VsmGraph

# 仿真语义版本：引擎口径发生变更（如 P0-1/P0-2 修复、P1-4 交付达成率口径修正、P2 欠交生命周期、
# 装配合流改为按品种齐料、V1.1.1 半开统计窗口与流量守恒口径、V1.1.1 审核整改的缓冲到缓冲出界计量 /
# 分位数置空 / 报废件独立 CT / BOM 独立子段零件单位、V1.2 T2.0 缓冲到缓冲转移后触发下游工序投料、
# V1.2 T2.2 工序到达 / 在机有效耗时 / 离去间隔在线变异系数、V1.3 T3.1 CONWIP 通行卡门控、
# 审计 1227 整改 Batch A：预热期不再静默截断、欠交完成率按未舍入合计判定、空队列不再记 100%、
# 制造边界在制品峰值全路径刷新、零 CT / 极端报废良率不再静默兜底）
# 时递增，使旧缓存自动失效。
# 与 backend.schemas.FLOW_BASIS_CURRENT（流动统计口径标识）职责不同、编号不要求同步：
# 引擎实现语义变化只递增本版本号，统计口径标识保持不变（如 V1.2 / V1.3 只改引擎不改计量口径）。
SIM_ENGINE_VERSION = "v1.3.1-sweep-boundary-audit-fix"


def build_sim_fingerprint(
    graph: VsmGraph,
    customer_demand_per_day: float,
    available_time_sec_per_day: float,
    config: SimulationConfigIn,
    products: list[ProductOut] | None = None,
    shift_calendars: dict[str, float] | None = None,
    daily_working_sec_override: float | None = None,
) -> str:
    """对一次仿真的全部输入（图谱/需求/工时/配置/产品/班次）生成稳定指纹。"""
    payload = {
        "engine": SIM_ENGINE_VERSION,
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
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def find_reusable_run(db: Session, alternative_id: str, fingerprint: str) -> SimulationRun | None:
    """查找指纹一致且已完成的历史仿真；指纹缺失（历史数据）一律视为不可复用。"""
    return db.scalar(
        select(SimulationRun)
        .where(
            SimulationRun.alternative_id == alternative_id,
            SimulationRun.status == "completed",
            SimulationRun.fingerprint == fingerprint,
        )
        .order_by(SimulationRun.created_at.desc(), SimulationRun.id.desc())
        .limit(1)
    )
