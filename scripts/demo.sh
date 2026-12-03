#!/usr/bin/env bash
# /docs 手工试跑的等价命令行版本：正常回报 + 补焊与回报交错 + 整单退回/拆单补报。
# 用法：BASE=http://localhost:8000 bash scripts/demo.sh
set -euo pipefail

BASE="${BASE:-http://localhost:8000}"

# 从响应 JSON 里取一个标量字段（依赖系统 python3）
jget() { python3 -c "import sys,json; print(json.load(sys.stdin)$1)"; }

call() {
  local method="$1"; shift
  local path="$1"; shift
  local body="${1:-}"
  echo ">>> $method $path ${body}"
  if [ -n "$body" ]; then
    curl -sS -X "$method" "$BASE$path" -H 'Content-Type: application/json' -d "$body" \
      | python3 -m json.tool
  else
    curl -sS -X "$method" "$BASE$path" | python3 -m json.tool
  fi
  echo
}

# 发 POST 并提取 id
post_id() {
  local path="$1"; local body="$2"
  curl -sS -X POST "$BASE$path" -H 'Content-Type: application/json' -d "$body" | jget "['id']"
}

echo "================ 0. 健康检查 ================"
call GET /health

echo "================ 1. 登记一条 1000mm 直焊缝 ================"
WELD_ID=$(post_id /welds '{"length_mm": 1000}')
call GET "/welds/$WELD_ID"

echo "================ 2. 正常流程：领单 [0,500) 并全额合格回报 ================"
O1=$(post_id /orders "{\"weld_id\":$WELD_ID,\"start_mm\":0,\"end_mm\":500,\"inspector\":\"zhang\"}")
echo "领单单号 O1=$O1"
call POST /reports "{\"order_id\":$O1,\"start_mm\":0,\"end_mm\":500,\"accept_partial\":true}"
call GET "/welds/$WELD_ID/pending"

echo "================ 3. 补焊 [200,300)：只扣已验范围覆盖部分 ================"
call POST "/welds/$WELD_ID/repairs" '{"start_mm":200,"end_mm":300}'
call GET "/welds/$WELD_ID"

echo "================ 4. 交错场景（当场收下）：领单 [500,900) 后又补焊 [600,700) ================"
O2=$(post_id /orders "{\"weld_id\":$WELD_ID,\"start_mm\":500,\"end_mm\":900,\"inspector\":\"li\"}")
echo "领单单号 O2=$O2"
call POST "/welds/$WELD_ID/repairs" '{"start_mm":600,"end_mm":700}'
echo "---- 4a. accept_partial=true：失效 [600,700)，其余当场收下 ----"
call POST /reports "{\"order_id\":$O2,\"start_mm\":500,\"end_mm\":900,\"accept_partial\":true}"

echo "================ 5. 交错场景（整单退回）：领单 [900,1000) 后补焊 [950,980) ================"
O3=$(post_id /orders "{\"weld_id\":$WELD_ID,\"start_mm\":900,\"end_mm\":1000,\"inspector\":\"wang\"}")
echo "领单单号 O3=$O3"
call POST "/welds/$WELD_ID/repairs" '{"start_mm":950,"end_mm":980}'
echo "---- 5a. accept_partial=false：整单退回，refill_ranges 给出可拆单补报范围 ----"
call POST /reports "{\"order_id\":$O3,\"start_mm\":900,\"end_mm\":1000,\"accept_partial\":false}"
echo "---- 5b. 凭原单 O3 拆开补报 [900,950)，无需重扫、无需重新领单 ----"
call POST /reports "{\"order_id\":$O3,\"start_mm\":900,\"end_mm\":950,\"accept_partial\":true}"
echo "---- 5c. 对补焊段开复扫单（reinspect）并验收 [950,980) ----"
O4=$(post_id /orders "{\"weld_id\":$WELD_ID,\"start_mm\":950,\"end_mm\":980,\"inspector\":\"wang\",\"order_type\":\"reinspect\"}")
echo "复扫单号 O4=$O4"
call POST /reports "{\"order_id\":$O4,\"start_mm\":950,\"end_mm\":980,\"accept_partial\":true}"
echo "---- 5d. 凭原单 O3 补报剩余 [980,1000) ----"
call POST /reports "{\"order_id\":$O3,\"start_mm\":980,\"end_mm\":1000,\"accept_partial\":true}"

echo "================ 6. 班长查看当前待扫区段 ================"
call GET "/welds/$WELD_ID/pending"
echo "================ 7. 焊缝全貌（补焊台账/已验/待扫） ================"
call GET "/welds/$WELD_ID"
echo "================ 8. 原单 O3 的回报流水（含退回与补报） ================"
call GET "/orders/$O3"
