"""SQLite 持久化层。

表结构：
- event_seq          全局单调事件序号（跨表判定补焊/领单先后）
- welds              焊缝（单条直焊缝，登记长度）
- repairs            补焊记录（每次补焊一个区段，登记时即从已验范围扣除，含复验状态）
- orders             探伤员领单（快照领单时刻的补焊记录，用于回报核对）
- reports            回报单（含失效范围、可拆单补报范围、状态）
- accepted_ranges    已入账的合格回报范围（逐笔保存，已验范围由其与补焊记录派生）
- reverified_ranges  补焊段已复扫合格的毫米级区间（支持分批复验、部分重开）
"""
from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator, List, Tuple

DB_PATH = os.environ.get("WELD_DB_PATH", os.path.join(os.getcwd(), "data", "weld.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS event_seq (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    next_seq INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS welds (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    length_mm   INTEGER NOT NULL,
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS repairs (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    weld_id    INTEGER NOT NULL REFERENCES welds(id),
    seq        INTEGER NOT NULL,
    start_mm   INTEGER NOT NULL,
    end_mm     INTEGER NOT NULL,
    reverified INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    weld_id            INTEGER NOT NULL REFERENCES welds(id),
    seq                INTEGER NOT NULL,
    order_type         TEXT    NOT NULL DEFAULT 'original',
    start_mm           INTEGER NOT NULL,
    end_mm             INTEGER NOT NULL,
    inspector          TEXT    NOT NULL,
    pickup_repair_json TEXT    NOT NULL,
    created_at         TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS reports (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id             INTEGER NOT NULL REFERENCES orders(id),
    reported_start_mm    INTEGER NOT NULL,
    reported_end_mm      INTEGER NOT NULL,
    accepted             INTEGER NOT NULL,
    accepted_ranges_json TEXT    NOT NULL,
    invalid_ranges_json  TEXT    NOT NULL,
    refill_ranges_json   TEXT    NOT NULL,
    note                 TEXT    NOT NULL DEFAULT '',
    created_at           TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS accepted_ranges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    weld_id    INTEGER NOT NULL REFERENCES welds(id),
    report_id  INTEGER NOT NULL REFERENCES reports(id),
    start_mm   INTEGER NOT NULL,
    end_mm     INTEGER NOT NULL,
    created_at TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS reverified_ranges (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    weld_id    INTEGER NOT NULL REFERENCES welds(id),
    repair_id  INTEGER NOT NULL REFERENCES repairs(id),
    report_id  INTEGER NOT NULL REFERENCES reports(id),
    start_mm   INTEGER NOT NULL,
    end_mm     INTEGER NOT NULL,
    created_at TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_repairs_weld ON repairs(weld_id, seq);
CREATE INDEX IF NOT EXISTS idx_orders_weld ON orders(weld_id, seq);
CREATE INDEX IF NOT EXISTS idx_reports_order ON reports(order_id, id);
CREATE INDEX IF NOT EXISTS idx_accepted_weld ON accepted_ranges(weld_id, id);
CREATE INDEX IF NOT EXISTS idx_reverified_weld ON reverified_ranges(weld_id, id);
"""


def next_event_seq(conn: sqlite3.Connection) -> int:
    """全局单调事件序号：跨表（补焊/领单/回报）判定先后，避免同毫秒平局。"""
    conn.execute(
        "INSERT INTO event_seq (id, next_seq) VALUES (1, 1) "
        "ON CONFLICT(id) DO UPDATE SET next_seq = next_seq + 1"
    )
    row = conn.execute("SELECT next_seq FROM event_seq WHERE id = 1").fetchone()
    return int(row["next_seq"])


def utc_now_iso() -> str:
    """UTC 毫秒精度 ISO8601，字符串字典序即时间先后。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def dumps_ranges(ranges: List[Tuple[int, int]]) -> str:
    return json.dumps([[s, e] for s, e in ranges], ensure_ascii=False)


def loads_ranges(raw: str) -> List[Tuple[int, int]]:
    return [(int(s), int(e)) for s, e in json.loads(raw)]


def get_db_path() -> str:
    return DB_PATH


def init_db(db_path: str | None = None) -> None:
    path = db_path or DB_PATH
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with sqlite3.connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


@contextmanager
def connect(db_path: str | None = None) -> Iterator[sqlite3.Connection]:
    """每个请求一个连接，开启外键约束；写操作在同一事务内完成。"""
    path = db_path or DB_PATH
    init_db(path)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def row_to_weld(row: sqlite3.Row) -> dict[str, Any]:
    return {"id": row["id"], "length_mm": row["length_mm"], "created_at": row["created_at"]}


def row_to_repair(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "weld_id": row["weld_id"],
        "seq": row["seq"],
        "start_mm": row["start_mm"],
        "end_mm": row["end_mm"],
        "reverified": bool(row["reverified"]),
        "created_at": row["created_at"],
    }


def row_to_order(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "weld_id": row["weld_id"],
        "seq": row["seq"],
        "order_type": row["order_type"],
        "start_mm": row["start_mm"],
        "end_mm": row["end_mm"],
        "inspector": row["inspector"],
        "pickup_repairs": loads_ranges(row["pickup_repair_json"]),
        "created_at": row["created_at"],
    }


def row_to_report(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "order_id": row["order_id"],
        "reported_range": [row["reported_start_mm"], row["reported_end_mm"]],
        "accepted": bool(row["accepted"]),
        "accepted_ranges": loads_ranges(row["accepted_ranges_json"]),
        "invalid_ranges": loads_ranges(row["invalid_ranges_json"]),
        "refill_ranges": loads_ranges(row["refill_ranges_json"]),
        "note": row["note"],
        "created_at": row["created_at"],
    }
