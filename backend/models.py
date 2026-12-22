"""SQLite ORM 实体模型（覆盖 Phase 1 核心表及 Phase 2-3 预留扩展表）。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.db import Base


def _uuid() -> str:
    return str(uuid.uuid4())


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Project(Base):
    """VSM 项目主表。"""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    customer_demand_per_day: Mapped[float] = mapped_column(Float, default=400.0, nullable=False)
    available_time_sec_per_day: Mapped[float] = mapped_column(Float, default=28800.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    alternatives: Mapped[list[Alternative]] = relationship(
        back_populates="project", cascade="all, delete-orphan", order_by="Alternative.sort_index"
    )
    products: Mapped[list[Product]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )
    shift_calendars: Mapped[list[ShiftCalendar]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class Alternative(Base):
    """同一项目下的价值流方案/场景（现状图 As-Is、未来图 To-Be 等）。"""

    __tablename__ = "alternatives"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    is_main: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    sort_index: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    customer_demand_per_day: Mapped[float] = mapped_column(Float, default=400.0, nullable=False)
    available_time_sec_per_day: Mapped[float] = mapped_column(Float, default=28800.0, nullable=False)
    graph_json: Mapped[str] = mapped_column(Text, default='{"nodes":[],"edges":[]}', nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    project: Mapped[Project] = relationship(back_populates="alternatives")
    simulation_runs: Mapped[list[SimulationRun]] = relationship(
        back_populates="alternative", cascade="all, delete-orphan"
    )
    information_flow_model: Mapped[InformationFlowModel | None] = relationship(
        back_populates="alternative", cascade="all, delete-orphan", uselist=False
    )
    resilience_scenarios: Mapped[list[ResilienceScenario]] = relationship(
        back_populates="alternative", cascade="all, delete-orphan"
    )
    field_evidences: Mapped[list[FieldEvidence]] = relationship(
        back_populates="alternative", cascade="all, delete-orphan"
    )
    input_snapshots: Mapped[list[InputSnapshot]] = relationship(
        back_populates="alternative", cascade="all, delete-orphan"
    )


class Product(Base):
    """产品族定义（Phase 1 预置，Phase 2 多产品混线仿真扩展）。"""

    __tablename__ = "products"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    sku_code: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    daily_demand: Mapped[float] = mapped_column(Float, default=100.0, nullable=False)
    mix_ratio: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)

    project: Mapped[Project] = relationship(back_populates="products")


class ShiftCalendar(Base):
    """班次日历表（Phase 2 预留）。"""

    __tablename__ = "shift_calendars"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    shifts_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    project: Mapped[Project] = relationship(back_populates="shift_calendars")


class SimulationRun(Base):
    """离散事件仿真运行记录表（Phase 2 预留）。"""

    __tablename__ = "simulation_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    alternative_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("alternatives.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(32), default="pending", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    result_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    fingerprint: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    snapshot_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    alternative: Mapped[Alternative] = relationship(back_populates="simulation_runs")


class InformationFlowModel(Base):
    """VSM 4.0 信息流泳道矩阵图持久化模型（Phase 3）。"""

    __tablename__ = "information_flow_models"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    alternative_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("alternatives.id", ondelete="CASCADE"), nullable=False, unique=True, index=True
    )
    model_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    digital_score: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    alternative: Mapped[Alternative] = relationship(back_populates="information_flow_model")


class ResilienceScenario(Base):
    """供应链韧性与扰动情景表（Phase 3 预留）。"""

    __tablename__ = "resilience_scenarios"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    alternative_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("alternatives.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    disruption_type: Mapped[str] = mapped_column(String(64), default="supplier_outage", nullable=False)
    target_node_id: Mapped[str] = mapped_column(String(100), default="", nullable=False)
    duration_hours: Mapped[float] = mapped_column(Float, default=24.0, nullable=False)
    severity: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    result_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    request_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    snapshot_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)

    alternative: Mapped[Alternative] = relationship(back_populates="resilience_scenarios")


class InputSnapshot(Base):
    """一次仿真/韧性分析当时的输入快照（按方案 + input_hash 去重）。

    保存可复算的全部输入：图谱、产品、班次日历、需求、工时与仿真配置。
    历史结果通过 ``simulation_runs.snapshot_id`` / ``resilience_scenarios.snapshot_id``
    关联到具体输入版本，用于展示"本结果基于何版本输入"、查看当时图谱与按当时输入重跑。
    """

    __tablename__ = "input_snapshots"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    alternative_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("alternatives.id", ondelete="CASCADE"), nullable=False, index=True
    )
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    graph_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    graph_json: Mapped[str] = mapped_column(Text, default='{"nodes":[],"edges":[]}', nullable=False)
    products_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    shift_calendars_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    config_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    customer_demand_per_day: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    available_time_sec_per_day: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    daily_working_sec_override: Mapped[float | None] = mapped_column(Float, nullable=True)
    node_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    edge_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    product_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    alternative: Mapped[Alternative] = relationship(back_populates="input_snapshots")

    __table_args__ = (
        UniqueConstraint("alternative_id", "input_hash", name="uq_input_snapshots_alt_hash"),
    )


class FieldEvidence(Base):
    """现场采集挂载的照片/语音证据附件。"""

    __tablename__ = "field_evidences"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    alternative_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("alternatives.id", ondelete="CASCADE"), nullable=False, index=True
    )
    node_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(100), default="application/octet-stream", nullable=False)
    storage_relpath: Mapped[str] = mapped_column(String(500), nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_sec: Mapped[float | None] = mapped_column(Float, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    alternative: Mapped[Alternative] = relationship(back_populates="field_evidences")
