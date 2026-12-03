"""区间工具函数。

所有位置均为整数毫米，区间统一采用「含起点、不含终点」的左闭右开语义 [start, end)。
"""
from __future__ import annotations

from typing import List, Sequence, Tuple

Range = Tuple[int, int]


def is_valid_range(start: int, end: int) -> bool:
    """合法区间：起点非负且严格小于终点。"""
    return isinstance(start, int) and isinstance(end, int) and start >= 0 and start < end


def validate_range(start: int, end: int) -> None:
    if not is_valid_range(start, end):
        raise ValueError(f"非法区间 [{start}, {end})：要求 0 <= start < end，且均为整数")


def merge(ranges: Sequence[Range]) -> List[Range]:
    """把若干区间合并为互不相交、按起点升序排列的并集。"""
    validated = sorted((s, e) for s, e in ranges)
    merged: List[Range] = []
    for start, end in validated:
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
        else:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
    return merged


def intersect(a: Range, b: Range) -> List[Range]:
    """两个区间的交集（至多一段）。"""
    start = max(a[0], b[0])
    end = min(a[1], b[1])
    return [(start, end)] if start < end else []


def intersection(a: Sequence[Range], b: Sequence[Range]) -> List[Range]:
    """两组区间的交集。"""
    out: List[Range] = []
    for ra in a:
        for rb in b:
            out.extend(intersect(ra, rb))
    return merge(out)


def subtract(a: Sequence[Range], b: Sequence[Range]) -> List[Range]:
    """从区间组 a 中扣掉区间组 b 覆盖的部分，返回差集。"""
    result: List[Range] = []
    for a_start, a_end in a:
        pieces: List[Range] = [(a_start, a_end)]
        for b_start, b_end in b:
            next_pieces: List[Range] = []
            for p_start, p_end in pieces:
                if b_end <= p_start or b_start >= p_end:
                    next_pieces.append((p_start, p_end))  # 不相交，整段保留
                else:
                    if b_start > p_start:
                        next_pieces.append((p_start, b_start))  # 左侧残余
                    if b_end < p_end:
                        next_pieces.append((b_end, p_end))  # 右侧残余
            pieces = next_pieces
        result.extend(pieces)
    return merge(result)


def union(a: Sequence[Range], b: Sequence[Range]) -> List[Range]:
    """两组区间的并集。"""
    return merge(list(a) + list(b))


def within(inner: Sequence[Range], outer: Range) -> bool:
    """inner 是否完全落在 outer 之内。"""
    o_start, o_end = outer
    return all(o_start <= s < e <= o_end for s, e in inner)


def total_length(ranges: Sequence[Range]) -> int:
    """区间组覆盖的总长度（毫米）。"""
    return sum(e - s for s, e in merge(ranges))
