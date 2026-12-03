"""端到端场景测试：正常回报、补焊与回报交错、整单退回与拆单补报。"""


def _ranges(items):
    return [[r["start_mm"], r["end_mm"]] for r in items]


def test_health_and_weld_registration(client):
    assert client.get("/health").json() == {"status": "ok"}
    r = client.post("/welds", json={"length_mm": 1000})
    assert r.status_code == 201
    weld = r.json()
    assert weld["length_mm"] == 1000
    assert weld["pending_ranges"] == [{"start_mm": 0, "end_mm": 1000}]
    assert weld["verified_ranges"] == []
    assert weld["repair_ranges"] == []


def test_validation_errors(client):
    client.post("/welds", json={"length_mm": 100})
    # 反向区间
    r = client.post("/welds/1/repairs", json={"start_mm": 50, "end_mm": 50})
    assert r.status_code == 422
    # 超出焊缝
    r = client.post("/welds/1/repairs", json={"start_mm": 90, "end_mm": 110})
    assert r.status_code == 400
    # 不存在的焊缝
    assert client.get("/welds/999").status_code == 404


def test_normal_report_full_flow(client):
    """场景一：领单 -> 全额合格回报 -> 待扫缩小。"""
    client.post("/welds", json={"length_mm": 1000})
    r = client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 0, "end_mm": 500, "inspector": "zhang"},
    )
    assert r.status_code == 201
    order = r.json()
    assert order["id"] == 1
    assert order["pickup_repairs"] == []

    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 0, "end_mm": 500, "accept_partial": True},
    )
    assert r.status_code == 201
    rep = r.json()
    assert rep["accepted"] is True
    assert _ranges(rep["accepted_ranges"]) == [[0, 500]]
    assert rep["invalid_ranges"] == []

    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 500]]
    assert _ranges(detail["pending_ranges"]) == [[500, 1000]]

    # 班长待扫接口
    pending = client.get("/welds/1/pending").json()
    assert _ranges(pending["pending_ranges"]) == [[500, 1000]]


def test_repair_deducts_only_verified_part(client):
    """补焊入账只扣已验范围中被覆盖的部分；落在未验段的部分不产生扣除。"""
    client.post("/welds", json={"length_mm": 1000})
    client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 0, "end_mm": 500, "inspector": "zhang"},
    )
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 500})

    # 补焊 [200,300)：全部落在已验范围，应扣掉这 100mm
    r = client.post("/welds/1/repairs", json={"start_mm": 200, "end_mm": 300})
    repair = r.json()
    assert _ranges(repair["removed_verified_ranges"]) == [[200, 300]]

    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 200], [300, 500]]
    # 待扫：补焊段仍待复验 + 从未验收的 [500,1000)
    assert _ranges(detail["pending_ranges"]) == [[500, 1000]]
    assert _ranges(detail["repair_ranges"]) == [[200, 300]]
    assert _ranges(detail["open_repair_ranges"]) == [[200, 300]]

    # 再补一段跨已验/未验边界 [450,600)：只扣已验的 [450,500)
    r = client.post("/welds/1/repairs", json={"start_mm": 450, "end_mm": 600})
    repair = r.json()
    assert _ranges(repair["removed_verified_ranges"]) == [[450, 500]]
    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 200], [300, 450]]
    assert _ranges(detail["repair_ranges"]) == [[200, 300], [450, 600]]
    assert _ranges(detail["open_repair_ranges"]) == [[200, 300], [450, 600]]


def test_interleaved_repair_and_report_accept_partial(client):
    """场景二（当场收下）：领单后补焊，回报时失效部分被剔除、其余收下。"""
    client.post("/welds", json={"length_mm": 1000})
    client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 0, "end_mm": 500, "inspector": "li"},
    )
    # 领单之后补焊 [100,200)
    client.post("/welds/1/repairs", json={"start_mm": 100, "end_mm": 200})

    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 0, "end_mm": 500, "accept_partial": True},
    )
    rep = r.json()
    assert rep["accepted"] is True
    # 失效范围
    assert _ranges(rep["invalid_ranges"]) == [[100, 200]]
    # 收下的合格范围为两侧残余
    assert _ranges(rep["accepted_ranges"]) == [[0, 100], [200, 500]]

    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 100], [200, 500]]
    assert _ranges(detail["repair_ranges"]) == [[100, 200]]


def test_interleaved_repair_and_report_reject_then_refill(client):
    """场景二（整单退回）：退回给出可拆单补报范围，补报按原单补焊快照核对。"""
    client.post("/welds", json={"length_mm": 1000})
    client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 0, "end_mm": 500, "inspector": "wang"},
    )
    # 领单后补焊两段
    client.post("/welds/1/repairs", json={"start_mm": 100, "end_mm": 200})
    client.post("/welds/1/repairs", json={"start_mm": 300, "end_mm": 350})

    # 整单退回
    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 0, "end_mm": 500, "accept_partial": False},
    )
    rep = r.json()
    assert rep["accepted"] is False
    assert _ranges(rep["invalid_ranges"]) == [[100, 200], [300, 350]]
    # 可凭原单拆开补报的范围（无需重扫）
    assert _ranges(rep["refill_ranges"]) == [[0, 100], [200, 300], [350, 500]]
    # 退回不入账
    detail = client.get("/welds/1").json()
    assert detail["verified_ranges"] == []

    # 补报第一段：仍按原单核对，正常入账，无需重新领单
    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 0, "end_mm": 100, "accept_partial": True},
    )
    assert r.json()["accepted"] is True
    assert _ranges(r.json()["accepted_ranges"]) == [[0, 100]]

    # 试图把补焊段当合格补报：不会入账（按原单快照/补焊记录核对）
    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 100, "end_mm": 200, "accept_partial": True},
    )
    rep = r.json()
    assert rep["accepted"] is False
    assert _ranges(rep["invalid_ranges"]) == [[100, 200]]
    assert rep["accepted_ranges"] == []

    # 补报剩余两段
    for s, e in [(200, 300), (350, 500)]:
        r = client.post(
            "/reports",
            json={"order_id": 1, "start_mm": s, "end_mm": e, "accept_partial": True},
        )
        assert r.json()["accepted"] is True

    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 100], [200, 300], [350, 500]]


def test_repair_before_pickup_is_in_snapshot(client):
    """领单前的补焊进入快照：回报中覆盖补焊段的部分不会被当作合格入账。"""
    client.post("/welds", json={"length_mm": 1000})
    client.post("/welds/1/repairs", json={"start_mm": 100, "end_mm": 200})

    r = client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 0, "end_mm": 500, "inspector": "zhao"},
    )
    assert _ranges(r.json()["pickup_repairs"]) == [[100, 200]]

    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 0, "end_mm": 500, "accept_partial": True},
    )
    rep = r.json()
    # 领单前补焊不算“失效”（invalid 只统计领单后新增），但不会入账
    assert rep["invalid_ranges"] == []
    assert _ranges(rep["accepted_ranges"]) == [[0, 100], [200, 500]]


def test_report_outside_order_rejected(client):
    client.post("/welds", json={"length_mm": 1000})
    client.post(
        "/orders",
        json={"weld_id": 1, "start_mm": 100, "end_mm": 300, "inspector": "sun"},
    )
    r = client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 50, "end_mm": 300, "accept_partial": True},
    )
    assert r.status_code == 400


def test_repair_then_reinspect_completes_pending(client):
    """补焊段重扫合格后重新入账：复扫单（reinspect）可验收补焊段，待扫随之消失。"""
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    )
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 100})
    # 补焊 [20,40)，已验范围被扣
    client.post("/welds/1/repairs", json={"start_mm": 20, "end_mm": 40})
    detail = client.get("/welds/1").json()
    assert _ranges(detail["repair_ranges"]) == [[20, 40]]
    assert _ranges(detail["verified_ranges"]) == [[0, 20], [40, 100]]

    # 对补焊段开复扫单、重扫合格回报
    r = client.post(
        "/orders",
        json={
            "weld_id": 1, "start_mm": 20, "end_mm": 40,
            "inspector": "b", "order_type": "reinspect",
        },
    )
    order2 = r.json()
    assert order2["order_type"] == "reinspect"
    assert _ranges(order2["pickup_repairs"]) == [[20, 40]]

    r = client.post(
        "/reports",
        json={"order_id": order2["id"], "start_mm": 20, "end_mm": 40},
    )
    rep = r.json()
    assert rep["accepted"] is True
    assert _ranges(rep["accepted_ranges"]) == [[20, 40]]

    detail = client.get("/welds/1").json()
    # 补焊记录保留用于追溯，但其区段重扫合格后回到已验范围、不再待复验
    assert _ranges(detail["repair_ranges"]) == [[20, 40]]
    assert _ranges(detail["open_repair_ranges"]) == []
    assert _ranges(detail["verified_ranges"]) == [[0, 100]]
    assert _ranges(detail["pending_ranges"]) == []

    # 补焊台账中该段标记为已复验
    repairs = client.get("/welds/1/repairs").json()
    assert repairs[0]["reverified"] is True

    # 再次补焊同一段：已复验段被重新打开，已验范围再次被扣
    r = client.post("/welds/1/repairs", json={"start_mm": 20, "end_mm": 40})
    assert _ranges(r.json()["removed_verified_ranges"]) == [[20, 40]]
    detail = client.get("/welds/1").json()
    assert _ranges(detail["open_repair_ranges"]) == [[20, 40]]
    assert _ranges(detail["verified_ranges"]) == [[0, 20], [40, 100]]
    repairs = client.get("/welds/1/repairs").json()
    assert repairs[0]["reverified"] is False  # 旧记录重新待复验
    assert repairs[1]["reverified"] is False


def test_reinspect_order_hit_by_new_repair(client):
    """复扫单领单后又补焊：新补焊部分依旧失效，其余当场收下。"""
    client.post("/welds", json={"length_mm": 100})
    # 第一次补焊 [10,30)
    client.post("/welds/1/repairs", json={"start_mm": 10, "end_mm": 30})
    # 开复扫单覆盖补焊段
    r = client.post(
        "/orders",
        json={
            "weld_id": 1, "start_mm": 10, "end_mm": 30,
            "inspector": "b", "order_type": "reinspect",
        },
    )
    order_id = r.json()["id"]
    # 领单后又补焊 [20,25)
    client.post("/welds/1/repairs", json={"start_mm": 20, "end_mm": 25})

    r = client.post(
        "/reports",
        json={"order_id": order_id, "start_mm": 10, "end_mm": 30},
    )
    rep = r.json()
    assert rep["accepted"] is True
    assert _ranges(rep["invalid_ranges"]) == [[20, 25]]
    assert _ranges(rep["accepted_ranges"]) == [[10, 20], [25, 30]]


def test_idempotent_duplicate_report(client):
    """重复回报同一范围不会重复入账。"""
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    )
    client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 60})
    r = client.post("/reports", json={"order_id": 1, "start_mm": 0, "end_mm": 60})
    rep = r.json()
    assert rep["accepted"] is False
    assert rep["accepted_ranges"] == []

    detail = client.get("/welds/1").json()
    assert _ranges(detail["verified_ranges"]) == [[0, 60]]


def test_order_detail_lists_reports(client):
    client.post("/welds", json={"length_mm": 100})
    client.post(
        "/orders", json={"weld_id": 1, "start_mm": 0, "end_mm": 100, "inspector": "a"}
    )
    client.post("/welds/1/repairs", json={"start_mm": 10, "end_mm": 20})
    client.post(
        "/reports",
        json={"order_id": 1, "start_mm": 0, "end_mm": 100, "accept_partial": False},
    )
    detail = client.get("/orders/1").json()
    assert len(detail["reports"]) == 1
    assert _ranges(detail["reports"][0]["refill_ranges"]) == [
        [0, 10],
        [20, 100],
    ]
