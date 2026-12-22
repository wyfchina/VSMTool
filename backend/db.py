"""SQLAlchemy 数据库连接与会话管理。"""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from backend.config import get_db_path


class Base(DeclarativeBase):
    """ORM 模型基类。"""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None
_current_db_path: Path | None = None


def _build_engine(db_path: Path) -> Engine:
    engine = create_engine(
        f"sqlite:///{db_path.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.close()

    return engine


def get_engine() -> Engine:
    """获取当前 SQLite 引擎；若环境变量路径变化则自动重建。"""
    global _engine, _session_factory, _current_db_path
    target = get_db_path()
    if _engine is None or _current_db_path != target:
        if _engine is not None:
            _engine.dispose()
        _engine = _build_engine(target)
        _session_factory = sessionmaker(bind=_engine, autoflush=False, autocommit=False, future=True)
        _current_db_path = target
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    get_engine()
    assert _session_factory is not None
    return _session_factory


# 轻量增量列迁移注册表：(表名, 列名, ALTER TABLE ADD COLUMN 子句)
_SCHEMA_MIGRATIONS: list[tuple[str, str, str]] = [
    ("simulation_runs", "fingerprint", "fingerprint VARCHAR(64)"),
    ("resilience_scenarios", "request_json", "request_json TEXT"),
    # B 档可追溯性：历史结果关联到输入快照（新表 input_snapshots 由 create_all 建出）
    ("simulation_runs", "snapshot_id", "snapshot_id VARCHAR(36)"),
    ("resilience_scenarios", "snapshot_id", "snapshot_id VARCHAR(36)"),
]


def _ensure_schema_migrations(engine: Engine) -> None:
    """检查已有 SQLite 表并在缺失新增列时执行幂等 ALTER TABLE 迁移。"""
    if not _SCHEMA_MIGRATIONS:
        return
    with engine.begin() as conn:
        for table_name, col_name, col_def in _SCHEMA_MIGRATIONS:
            cols = {row[1] for row in conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()}
            if cols and col_name not in cols:
                conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {col_def}"))


def init_db() -> None:
    """初始化所有数据表并执行轻量增量结构迁移。"""
    import backend.models  # noqa: F401

    engine = get_engine()
    Base.metadata.create_all(bind=engine)
    _ensure_schema_migrations(engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖注入：提供请求级数据库会话。"""
    db = get_session_factory()()
    try:
        yield db
    finally:
        db.close()
