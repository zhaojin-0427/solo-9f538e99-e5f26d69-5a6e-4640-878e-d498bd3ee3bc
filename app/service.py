"""领域服务：焊缝登记、补焊入账、领单、回报核对、待扫查询。

核心规则
--------
1. 位置为整数毫米，区间一律 [start, end)，含起点不含终点。
2. 补焊入账时，只从「已验范围」扣掉本次补焊覆盖的部分；补焊可登记在未验收段。
   补焊段进入待复验台账；复扫合格后毫米级登记复验，已验范围相应恢复。
3. 探伤员按区段领单，单号回报合格范围。领单时快照当时的补焊记录。
   - original：原扫查单，快照中的补焊段不会被当作原扫查合格结果；
   - reinspect：补焊后复扫单，用于验收补焊段。
4. 回报时，与「领单之后新增补焊」相交的部分列为失效范围：
   - accept_partial=True：收下其余合格结果（入账为已验范围）；
   - accept_partial=False：整单退回，列出可凭原单拆开补报的范围，免去重扫。
5. 补报仍按原单领单时的补焊记录核对，即领单后的补焊段在补报中依旧失效，
   不会被重复验收。
6. 已验范围 = 已入账合格范围 − 仍待复验的补焊段（派生，始终最新）。
7. 待扫区段 = [0, length) − 已验范围 − 仍待复验的补焊段；
   待复验补焊段在 open_repair_ranges 中单列，不计入待扫。
"""
from __future__ import annotations

import sqlite3
from typing import Any

from . import database as db
from .intervals import Range, intersection, merge, subtract, within

# 事件先后由全局单调 seq 判定（见 database.next_event_seq），
# 同毫秒写入也不会出现平局；created_at 仅用于展示。


class DomainError(Exception):
    """业务规则错误，API 层映射为 400。"""


def _get_weld(conn: sqlite3.Connection, weld_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM welds WHERE id = ?", (weld_id,)).fetchone()
    if row is None:
        raise DomainError(f"焊缝 {weld_id} 不存在")
    return row


def _get_order(conn: sqlite3.Connection, order_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise DomainError(f"单号 {order_id} 不存在")
    return row


def _repair_ranges(conn: sqlite3.Connection, weld_id: int) -> list[Range]:
    """全部补焊区段（含已复验合格的，用于补焊台账与领单快照）。"""
    rows = conn.execute(
        "SELECT start_mm, end_mm FROM repairs WHERE weld_id = ? ORDER BY seq", (weld_id,)
    ).fetchall()
    return merge([(r["start_mm"], r["end_mm"]) for r in rows])


def _reverified_ranges(conn: sqlite3.Connection, weld_id: int) -> list[Range]:
    """已复扫合格的补焊区段（毫米级，支持同条补焊分批复验）。"""
    rows = conn.execute(
        "SELECT start_mm, end_mm FROM reverified_ranges WHERE weld_id = ? ORDER BY id",
        (weld_id,),
    ).fetchall()
    return merge([(r["start_mm"], r["end_mm"]) for r in rows])


def _open_repair_ranges(conn: sqlite3.Connection, weld_id: int) -> list[Range]:
    """仍待复验的补焊区段 = 全部补焊段 − 已复扫合格部分。"""
    return subtract(_repair_ranges(conn, weld_id), _reverified_ranges(conn, weld_id))


def _mark_repairs_reverified(
    conn: sqlite3.Connection, weld_id: int, ranges: list[Range], report_id: int, now: str
) -> None:
    """合格入账与待复验补焊段相交的毫米级部分登记为已复验，并回写整条状态。"""
    if not ranges:
        return
    covered = merge(ranges)
    rows = conn.execute(
        "SELECT id, start_mm, end_mm, reverified FROM repairs "
        "WHERE weld_id = ? ORDER BY seq",
        (weld_id,),
    ).fetchall()
    for row in rows:
        rep_range: Range = (row["start_mm"], row["end_mm"])
        for s, e in intersection([rep_range], covered):
            conn.execute(
                """
                INSERT INTO reverified_ranges
                    (weld_id, repair_id, report_id, start_mm, end_mm, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (weld_id, row["id"], report_id, s, e, now),
            )
        # 整条补焊段是否已被复验区间完全覆盖
        done = subtract([rep_range], _reverified_ranges(conn, weld_id)) == []
        if done != bool(row["reverified"]):
            conn.execute("UPDATE repairs SET reverified = ? WHERE id = ?", (int(done), row["id"]))


def _repairs_after_pickup(conn: sqlite3.Connection, order: sqlite3.Row) -> list[Range]:
    """领单之后入账的补焊区段：补焊事件 seq 大于领单 seq。"""
    rows = conn.execute(
        """
        SELECT start_mm, end_mm FROM repairs
        WHERE weld_id = ? AND seq > ?
        ORDER BY seq
        """,
        (order["weld_id"], order["seq"]),
    ).fetchall()
    return merge([(r["start_mm"], r["end_mm"]) for r in rows])


def _accepted_ranges_raw(conn: sqlite3.Connection, weld_id: int) -> list[Range]:
    """已入账的合格回报原始范围（尚未扣补焊）。"""
    rows = conn.execute(
        "SELECT start_mm, end_mm FROM accepted_ranges WHERE weld_id = ? ORDER BY id",
        (weld_id,),
    ).fetchall()
    return merge([(r["start_mm"], r["end_mm"]) for r in rows])


def verified_ranges(conn: sqlite3.Connection, weld_id: int) -> list[Range]:
    """已验范围 = 入账合格范围 − 仍待复验的补焊覆盖。"""
    return subtract(_accepted_ranges_raw(conn, weld_id), _open_repair_ranges(conn, weld_id))


def pending_ranges(conn: sqlite3.Connection, weld_id: int) -> list[Range]:
    """当前待扫区段 = 全长 − 已验范围 − 仍待复验的补焊范围。

    待复验补焊段在补焊台账（open_repair_ranges）中单独跟踪，不计入待扫，
    避免同一毫米段在两个清单里重复出现。
    """
    weld = _get_weld(conn, weld_id)
    whole: list[Range] = [(0, weld["length_mm"])]
    covered = merge(verified_ranges(conn, weld_id) + _open_repair_ranges(conn, weld_id))
    return subtract(whole, covered)


# --------------------------------------------------------------------------- #
# 写操作
# --------------------------------------------------------------------------- #

def create_weld(conn: sqlite3.Connection, length_mm: int) -> dict[str, Any]:
    cur = conn.execute(
        "INSERT INTO welds (length_mm, created_at) VALUES (?, ?)",
        (length_mm, db.utc_now_iso()),
    )
    row = _get_weld(conn, cur.lastrowid)
    return db.row_to_weld(row)


def add_repair(conn: sqlite3.Connection, weld_id: int, start_mm: int, end_mm: int) -> dict[str, Any]:
    weld = _get_weld(conn, weld_id)
    if not (0 <= start_mm < end_mm <= weld["length_mm"]):
        raise DomainError(
            f"补焊区段 [{start_mm}, {end_mm}) 超出焊缝长度 {weld['length_mm']} 毫米"
        )
    before = verified_ranges(conn, weld_id)
    now = db.utc_now_iso()
    seq = db.next_event_seq(conn)
    cur = conn.execute(
        "INSERT INTO repairs (weld_id, seq, start_mm, end_mm, reverified, created_at) "
        "VALUES (?, ?, ?, ?, 0, ?)",
        (weld_id, seq, start_mm, end_mm, now),
    )
    new_repair_id = cur.lastrowid
    # 新补焊使相交毫米段的旧复验结论失效：按毫米精度从复验区间中扣除新补焊范围，
    # 未相交的复验结论仍然有效，不做整条重开。
    rv_rows = conn.execute(
        "SELECT id, repair_id, report_id, start_mm, end_mm FROM reverified_ranges "
        "WHERE weld_id = ? ORDER BY id",
        (weld_id,),
    ).fetchall()
    touched_repair_ids: set[int] = set()
    for rv in rv_rows:
        kept = subtract([(rv["start_mm"], rv["end_mm"])], [(start_mm, end_mm)])
        if kept == [(rv["start_mm"], rv["end_mm"])]:
            continue  # 不相交，原复验区间保留
        conn.execute("DELETE FROM reverified_ranges WHERE id = ?", (rv["id"],))
        for ks, ke in kept:
            conn.execute(
                """
                INSERT INTO reverified_ranges
                    (weld_id, repair_id, report_id, start_mm, end_mm, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (weld_id, rv["repair_id"], rv["report_id"], ks, ke, now),
            )
        touched_repair_ids.add(rv["repair_id"])
    # 受影响的旧补焊段：整条已被复验区间完全覆盖才保持已复验，否则重开
    for repair_id in touched_repair_ids:
        row = conn.execute(
            "SELECT start_mm, end_mm FROM repairs WHERE id = ?", (repair_id,)
        ).fetchone()
        rep_range: Range = (row["start_mm"], row["end_mm"])
        done = subtract([rep_range], _reverified_ranges(conn, weld_id)) == []
        conn.execute("UPDATE repairs SET reverified = ? WHERE id = ?", (int(done), repair_id))
    after = verified_ranges(conn, weld_id)
    removed = subtract(before, after)  # 本次补焊实际从已验范围扣掉的部分
    repair = db.row_to_repair(
        conn.execute("SELECT * FROM repairs WHERE id = ?", (new_repair_id,)).fetchone()
    )
    repair["removed_verified_ranges"] = removed
    return repair


def create_order(
    conn: sqlite3.Connection,
    weld_id: int,
    start_mm: int,
    end_mm: int,
    inspector: str,
    order_type: str = "original",
) -> dict[str, Any]:
    weld = _get_weld(conn, weld_id)
    if not (0 <= start_mm < end_mm <= weld["length_mm"]):
        raise DomainError(
            f"领单区段 [{start_mm}, {end_mm}) 超出焊缝长度 {weld['length_mm']} 毫米"
        )
    snapshot = _repair_ranges(conn, weld_id)  # 领单时刻补焊快照
    now = db.utc_now_iso()
    seq = db.next_event_seq(conn)
    cur = conn.execute(
        """
        INSERT INTO orders
            (weld_id, seq, order_type, start_mm, end_mm, inspector,
             pickup_repair_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            weld_id, seq, order_type, start_mm, end_mm, inspector,
            db.dumps_ranges(snapshot), now,
        ),
    )
    return db.row_to_order(_get_order(conn, cur.lastrowid))


def submit_report(
    conn: sqlite3.Connection, order_id: int, start_mm: int, end_mm: int, accept_partial: bool
) -> dict[str, Any]:
    order = _get_order(conn, order_id)
    order_range: Range = (order["start_mm"], order["end_mm"])
    reported: Range = (start_mm, end_mm)
    if not within([reported], order_range):
        raise DomainError(
            f"回报范围 [{start_mm}, {end_mm}) 超出领单区段 "
            f"[{order_range[0]}, {order_range[1]})"
        )

    new_repairs = _repairs_after_pickup(conn, order)
    invalid = intersection([reported], new_repairs)          # 领单后又补焊 → 失效
    good = subtract([reported], new_repairs)                 # 其余仍合格
    # 补报仍按原单入账时的补焊记录核对：
    # 仅对原扫查单（original）扣除领单时已存在的补焊段——该段不是原扫查合格结果；
    # 补焊后复扫单（reinspect）本就是为验收补焊段而开，快照补焊段允许入账。
    if order["order_type"] == "original":
        pickup_repairs = db.loads_ranges(order["pickup_repair_json"])
        good = subtract(good, pickup_repairs)
    # 幂等去重：与已入账合格范围重复的部分不再入账；
    # 但仍待复验的补焊段豁免——补焊已让原验收失效，复扫合格必须能重新入账。
    open_repairs = _open_repair_ranges(conn, order["weld_id"])
    already = subtract(_accepted_ranges_raw(conn, order["weld_id"]), open_repairs)
    good_new = subtract(good, already)
    refill = good  # 整单退回时，可凭原单拆开补报的范围

    now = db.utc_now_iso()
    accepted = accept_partial and bool(good_new)

    if accepted:
        cur = conn.execute(
            """
            INSERT INTO reports
                (order_id, reported_start_mm, reported_end_mm, accepted,
                 accepted_ranges_json, invalid_ranges_json, refill_ranges_json, note, created_at)
            VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
            """,
            (
                order_id, start_mm, end_mm,
                db.dumps_ranges(good_new), db.dumps_ranges(invalid),
                db.dumps_ranges(refill),
                "当场收下未失效合格范围" if invalid else "全部合格，直接入账",
                now,
            ),
        )
        report_id = cur.lastrowid
        for s, e in good_new:
            conn.execute(
                """
                INSERT INTO accepted_ranges (weld_id, report_id, start_mm, end_mm, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (order["weld_id"], report_id, s, e, now),
            )
        # 合格范围覆盖到的待复验补焊段，毫米级登记复验并回写整条状态
        _mark_repairs_reverified(conn, order["weld_id"], good_new, report_id, now)
    else:
        if accept_partial and not good_new:
            note = "回报全部落在领单后补焊段或已验范围，无新增合格结果可收"
        else:
            note = "整单退回：可按 refill_ranges 凭原单拆开补报，免去重扫"
        cur = conn.execute(
            """
            INSERT INTO reports
                (order_id, reported_start_mm, reported_end_mm, accepted,
                 accepted_ranges_json, invalid_ranges_json, refill_ranges_json, note, created_at)
            VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?)
            """,
            (
                order_id, start_mm, end_mm,
                db.dumps_ranges([]), db.dumps_ranges(invalid),
                db.dumps_ranges(refill), note, now,
            ),
        )
    return db.row_to_report(
        conn.execute("SELECT * FROM reports WHERE id = ?", (cur.lastrowid,)).fetchone()
    )


# --------------------------------------------------------------------------- #
# 查询
# --------------------------------------------------------------------------- #

def get_weld_detail(conn: sqlite3.Connection, weld_id: int) -> dict[str, Any]:
    weld = db.row_to_weld(_get_weld(conn, weld_id))
    weld["repair_ranges"] = _repair_ranges(conn, weld_id)
    weld["open_repair_ranges"] = _open_repair_ranges(conn, weld_id)
    weld["verified_ranges"] = verified_ranges(conn, weld_id)
    weld["pending_ranges"] = pending_ranges(conn, weld_id)
    return weld


def list_repairs(conn: sqlite3.Connection, weld_id: int) -> list[dict[str, Any]]:
    _get_weld(conn, weld_id)
    rows = conn.execute(
        "SELECT * FROM repairs WHERE weld_id = ? ORDER BY seq", (weld_id,)
    ).fetchall()
    return [db.row_to_repair(r) for r in rows]


def list_orders(conn: sqlite3.Connection, weld_id: int) -> list[dict[str, Any]]:
    _get_weld(conn, weld_id)
    rows = conn.execute(
        "SELECT * FROM orders WHERE weld_id = ? ORDER BY seq", (weld_id,)
    ).fetchall()
    return [db.row_to_order(r) for r in rows]


def get_order_detail(conn: sqlite3.Connection, order_id: int) -> dict[str, Any]:
    order = db.row_to_order(_get_order(conn, order_id))
    rows = conn.execute(
        "SELECT * FROM reports WHERE order_id = ? ORDER BY id", (order_id,)
    ).fetchall()
    order["reports"] = [db.row_to_report(r) for r in rows]
    return order
