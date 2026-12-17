"""路径与运行配置。"""

from __future__ import annotations

import os
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
OUTPUT_DIR = ROOT_DIR / "output"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

DEFAULT_DB_PATH = OUTPUT_DIR / "vsmtool.db"
FRONTEND_DIST_DIR = ROOT_DIR / "frontend" / "dist"


def get_db_path() -> Path:
    """返回 SQLite 数据库文件路径，支持通过环境变量覆盖（便于测试隔离）。"""
    env_path = os.environ.get("VSMTOOL_DB_PATH")
    if env_path:
        p = Path(env_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p
    return DEFAULT_DB_PATH


def get_evidence_root() -> Path:
    """返回现场采证附件存储根目录（随数据库目录隔离，便于测试清理）。"""
    root = get_db_path().parent / "field_evidence"
    root.mkdir(parents=True, exist_ok=True)
    return root
