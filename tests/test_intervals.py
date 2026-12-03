"""区间工具单元测试。"""
from app.intervals import (
    intersection,
    is_valid_range,
    merge,
    subtract,
    total_length,
    union,
    within,
)


def test_merge_touching_and_overlapping():
    assert merge([(0, 10), (10, 20), (15, 25), (30, 40)]) == [(0, 25), (30, 40)]


def test_subtract_basic():
    # [0,100) 扣掉中间一段，剩左右两段
    assert subtract([(0, 100)], [(40, 60)]) == [(0, 40), (60, 100)]
    # 扣掉整块
    assert subtract([(0, 10)], [(0, 10)]) == []
    # 不相交不动
    assert subtract([(0, 10)], [(20, 30)]) == [(0, 10)]


def test_subtract_multi_cut():
    # 多刀切割
    assert subtract([(0, 100)], [(10, 20), (30, 40), (0, 5)]) == [
        (5, 10),
        (20, 30),
        (40, 100),
    ]


def test_intersection():
    assert intersection([(0, 100)], [(50, 150)]) == [(50, 100)]
    assert intersection([(0, 10), (20, 30)], [(5, 25)]) == [(5, 10), (20, 25)]
    assert intersection([(0, 10)], [(10, 20)]) == []  # 左闭右开，端点相接不相交


def test_union():
    assert union([(0, 10)], [(5, 15), (20, 30)]) == [(0, 15), (20, 30)]


def test_within():
    assert within([(1, 2), (5, 9)], (0, 10))
    assert not within([(0, 11)], (0, 10))
    assert within([], (0, 10))


def test_validity_and_length():
    assert is_valid_range(0, 1)
    assert not is_valid_range(5, 5)
    assert not is_valid_range(-1, 5)
    assert total_length([(0, 10), (10, 20), (50, 55)]) == 25
