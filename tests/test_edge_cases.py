"""补充场景：多刀切割、边界端点、事件顺序稳定性。"""


def _ranges(items):
    return [[r["start_mm"], r["end_mm"]] for r in items]


def test_multiple_repairs_slice_verified(client):
    """一段已验范围被多次补焊切割后的已验/待扫形态。"""
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    )
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 100})

    for s, e in [(10, 20), (40, 50), (80, 90)]:
        client.post("/welds/1/repairs", json={"start_mm": s, "end_mm": e})

    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [
        [0, 10], [20, 40], [50, 80], [90, 100],
    ]
    assert _ranges(detail["open_repair_ranges"]) == [[10, 20], [40, 50], [80, 90]]
    # 待复验补焊段在补焊台账单列，不计入待扫；全长其余部分均已验
    assert detail["pending_ranges"] == []


def test_adjacent_ranges_half_open_semantics(client):
    """端点相接不算重叠：[0,50) 与 [50,100) 合并后覆盖 [0,100)。"""
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 50, "inspector": "a"}
    )
    client.post("/orders", json={"weld_id": 1, "start_mm": 50, "end_mm": 100, "inspector": "b"})
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 50})
    client.post("/reports", json={"order_id": 2, "start_mm": 50, "end_mm": 100})
    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 100]]
    assert detail["pending_ranges"] == []


def test_event_seq_orders_interleaving(client):
    """补焊与领单交错写入，seq 单调，领单后补焊判定不受同毫秒影响。"""
    client.post("/welds", json={"length_mm": 100})
    o1 = client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    ).json()
    client.post("/welds/1/repairs", json={"start_mm": 10, "end_mm": 20})
    o2 = client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "b"}
    ).json()
    client.post("/welds/1/repairs", json={"start_mm": 30, "end_mm": 40})

    assert o1["seq"] < o2["seq"]
    orders = client.get("/welds/1/orders").json()
    assert [o["seq"] for o in orders] == sorted(o["seq"] for o in orders)

    # 第一单：两段补焊都在领单后 -> 都失效
    r = client.post(
        "/reports",
        json={"order_id": o1["id"], "start_mm": 0, "end_mm": 100, "accept_partial": False},
    ).json()
    assert _ranges(r["invalid_ranges"]) == [[10, 20], [30, 40]]
    assert _ranges(r["refill_ranges"]) == [[0, 10], [20, 30], [40, 100]]

    # 第二单：只有 [30,40) 在领单后；[10,20) 在快照里，原单不验收
    r = client.post(
        "/reports",
        json={"order_id": o2["id"], "start_mm": 0, "end_mm": 100, "accept_partial": True},
    ).json()
    assert _ranges(r["invalid_ranges"]) == [[30, 40]]
    assert _ranges(r["accepted_ranges"]) == [[0, 10], [20, 30], [40, 100]]


def test_partial_repair_keeps_reverify_open(client):
    """补焊段只被合格范围部分覆盖时，保持待复验状态。"""
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    )
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 100})
    client.post("/welds/1/repairs", json={"start_mm": 20, "end_mm": 60})

    # 复扫单只回报左半段
    o = client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 20, "end_mm": 60, "inspector": "b",
              "order_type": "reinspect"},
    ).json()
    client.post("/reports", json={"order_id": o["id"], "start_mm": 20, "end_mm": 40})

    repairs = client.get("/welds/1/repairs").json()
    assert repairs[0]["reverified"] is False
    detail = client.get("/welds/1").json()
    # 毫米级跟踪：仍待复验的是 [40,60)，[20,40) 已复验并回到已验范围
    assert _ranges(detail["open_repair_ranges"]) == [[40, 60]]
    assert detail["pending_ranges"] == []
    assert _ranges(detail["verified_ranges"]) == [[0, 40], [60, 100]]


def test_repair_on_never_verified_segment(client):
    """补焊落在从未验收的区段：removed_verified_ranges 为空，但进入待复验台账。"""
    client.post("/welds", json={"length_mm": 100})
    r = client.post("/welds/1/repairs", json={"start_mm": 10, "end_mm": 20}).json()
    assert r["removed_verified_ranges"] == []
    detail = client.get("/welds/1").json()
    assert _ranges(detail["open_repair_ranges"]) == [[10, 20]]
    assert detail["verified_ranges"] == []
    assert _ranges(detail["pending_ranges"]) == [[0, 10], [20, 100]]


def test_integer_validation(client):
    """非整数位置被拒绝。"""
    r = client.post("/welds", json={"length_mm": 100.5})
    assert r.status_code == 422
    client.post("/welds", json={"length_mm": 100})
    r = client.post("/welds/1/repairs", json={"start_mm": 1.5, "end_mm": 10})
    assert r.status_code == 422


def test_new_repair_partially_reopens_reverified_segment(client):
    """新补焊与已复验旧段部分相交：只重开相交毫米段，未相交的复验结论保留。"""
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    )
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 100})
    # 补焊 [20,60) 并整段复验合格
    client.post("/welds/1/repairs", json={"start_mm": 20, "end_mm": 60})
    o = client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 20, "end_mm": 60, "inspector": "b",
              "order_type": "reinspect"},
    ).json()
    client.post("/reports", json={"order_id": o["id"], "start_mm": 20, "end_mm": 60})
    assert client.get("/welds/1").json()["verified_ranges"] == [
        {"start_mm": 0, "end_mm": 100}
    ]

    # 再补焊内部一小段 [40,50)：旧复验只应失效这一小段
    client.post("/welds/1/repairs", json={"start_mm": 40, "end_mm": 50})
    detail = client.get("/welds/1").json()
    assert _ranges(detail["open_repair_ranges"]) == [[40, 50]]
    assert _ranges(detail["verified_ranges"]) == [[0, 40], [50, 100]]
    repairs = client.get("/welds/1/repairs").json()
    assert repairs[0]["reverified"] is False  # 旧段未完全覆盖，重开
    assert repairs[1]["reverified"] is False

    # 复验新补焊段后，全部回到已验
    o2 = client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 40, "end_mm": 50, "inspector": "c",
              "order_type": "reinspect"},
    ).json()
    client.post("/reports", json={"order_id": o2["id"], "start_mm": 40, "end_mm": 50})
    detail = client.get("/welds/1").json()
    assert detail["open_repair_ranges"] == []
    assert _ranges(detail["verified_ranges"]) == [[0, 100]]
    assert detail["pending_ranges"] == []
