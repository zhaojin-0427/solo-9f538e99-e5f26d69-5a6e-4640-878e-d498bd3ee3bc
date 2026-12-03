# 直焊缝复扫交接服务

补焊只动一段、其余区段沿用原扫查结果的单条直焊缝复扫交接系统。
FastAPI + SQLite，位置一律**整数毫米**，区间统一为左闭右开 `[start, end)`（含起点、不含终点）。

## 业务规则

1. **登记焊缝**：录入焊缝长度（mm），初始全长均为待扫。
2. **补焊入账**：登记每次补焊的区段；只从**已验范围**扣掉补焊覆盖的部分
   （落在未验段的补焊不产生扣除），响应里的 `removed_verified_ranges` 即实际扣除范围。
   补焊段进入“待复验”状态；复扫合格入账后转为已复验，已验范围恢复。
3. **探伤员领单**：按区段领单，返回单号和领单时刻的补焊快照 `pickup_repairs`。
   - `order_type=original`：原扫查单，快照中的补焊段不会被当作原扫查合格结果入账；
   - `order_type=reinspect`：补焊后复扫单，用于验收补焊段。
4. **凭单号回报合格范围**：
   - 与**领单之后新增补焊**相交的部分列入 `invalid_ranges`（失效范围）；
   - `accept_partial=true`：当场收下其余合格结果（`accepted_ranges`）；
   - `accept_partial=false`：整单退回、不入账，`refill_ranges` 给出可**凭原单拆开补报**
     的范围，免去重扫；
   - 补报仍按原单入账时（领单时刻）的补焊记录核对，领单后的补焊段在补报中依旧失效。
5. **派生口径**（始终实时计算，不做冗余存储）：
   - 已验范围 = 已入账合格范围 − 仍待复验的补焊段；
   - 待扫区段 = 全长 − 已验范围 − 仍待复验的补焊段。
6. 事件先后由全局单调序号 `seq` 判定，同毫秒写入也不会产生平局。

## 启动

### Docker Compose（推荐）

```bash
docker compose up --build
# 打开 http://localhost:8000/docs
```

SQLite 数据保存在命名卷 `weld-data`（容器内 `/data/weld.db`）。

### 本地直接运行

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
WELD_DB_PATH=./data/weld.db .venv/bin/uvicorn app.main:app --reload
```

## 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/welds` | 登记焊缝（`length_mm`） |
| GET | `/welds/{id}` | 焊缝全貌：补焊台账、已验、待扫 |
| GET | `/welds/{id}/pending` | 班长查询当前待扫区段 |
| GET | `/welds/{id}/repairs` | 补焊记录（含 `reverified` 状态） |
| GET | `/welds/{id}/orders` | 该焊缝的领单列表 |
| POST | `/welds/{id}/repairs` | 补焊入账，返回实际扣除的已验范围 |
| POST | `/orders` | 探伤员按区段领单 |
| GET | `/orders/{id}` | 单号详情及回报流水 |
| POST | `/reports` | 凭单号回报合格范围 |

## /docs 试跑脚本

`scripts/demo.sh` 是与在 `/docs` 手工试跑等价的命令行版本，覆盖三条主线：
正常回报、补焊与回报交错（当场收下）、交错后整单退回并拆单补报。

```bash
bash scripts/demo.sh   # 默认 BASE=http://localhost:8000
```

## 测试

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest tests/ -q
```

- `tests/test_intervals.py`：区间合并/交集/差集等纯函数；
- `tests/test_api.py`：端到端场景（正常、交错、退回补报、复扫、幂等、校验错误）。

## 目录结构

```
app/
  intervals.py   左闭右开区间运算（合并、交集、差集、并集）
  database.py    SQLite 连接、建表、全局事件序号
  schemas.py     Pydantic 请求模型（整数毫米校验）
  service.py     领域规则：补焊扣减、领单快照、回报核对、待扫派生
  main.py        FastAPI 路由
scripts/demo.sh  /docs 等价试跑脚本
tests/           单元 + 端到端测试
```
