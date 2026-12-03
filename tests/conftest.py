"""pytest 夹具：每个用例独立的临时 SQLite 库 + TestClient。"""
import os
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(monkeypatch):
    tmpdir = tempfile.mkdtemp(prefix="weld_test_")
    db_path = os.path.join(tmpdir, "test.db")
    monkeypatch.setenv("WELD_DB_PATH", db_path)

    # 延迟导入；main 模块以 `from . import database as db` 引用，
    # 必须同时 patch 两个模块上的 DB_PATH，连接才会落到临时库。
    from app import database, main

    monkeypatch.setattr(database, "DB_PATH", db_path)
    monkeypatch.setattr(main.db, "DB_PATH", db_path)
    database.init_db(db_path)

    with TestClient(main.app) as c:
        yield c
