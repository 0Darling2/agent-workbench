"""
E1 业务数据确定性生成器（评测驱动子项目，用户裁决 m02683）
职责：用固定 seed 生成可复现的 mock 业务库（50SKU/3仓/30天库存快照/~5千订单），
      写 CSV + 冻结哈希清单，并灌入 platform PG。参考日 2026-12-05（绝对日期，数据冻结）。
为什么：评测标准答案要"独立算、留依据、可复算"，数据必须确定性冻结，不能每次跑都变。
运行：uv run --project engine python scripts/gen_business_data.py
参照：docs/design/评测集设计.md §6；口径见 docs/wiki/05-metric-definitions.md。
"""
import csv
import hashlib
import io
import json
import random
from datetime import date, timedelta
from pathlib import Path

import psycopg

# ---- 冻结参数（用户裁决 B：今天 2026-12-05，先小规模）----
SEED = 20261205                      # 固定 seed → 每次生成完全一致
REFERENCE_DATE = date(2026, 12, 5)   # 参考"今天"，绝对日期
DAYS = 30                            # 快照区间 2026-11-06 .. 2026-12-05
N_SKU = 50
N_ORDERS = 5000
DATES = [REFERENCE_DATE - timedelta(days=DAYS - 1 - i) for i in range(DAYS)]

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "business"
OUT.mkdir(parents=True, exist_ok=True)

WAREHOUSES = [
    ("WH-EAST", "华东仓", "华东"),
    ("WH-SOUTH", "华南仓", "华南"),
    ("WH-NORTH", "华北仓", "华北"),
]
CATEGORIES = ["饮料", "食品", "日用", "电子", "服饰"]
UNITS = ["件", "箱", "瓶"]


def gen_sku(rng):
    """50 个 SKU，属性确定性生成；SKU-041..050 设为滞销（无订单），供"无数据"组题。"""
    rows = []
    for i in range(N_SKU):
        sid = f"SKU-{i + 1:03d}"
        cat = CATEGORIES[i % len(CATEGORIES)]
        rows.append((
            sid,
            f"{cat}商品{i + 1:03d}",
            cat,
            UNITS[i % len(UNITS)],
            round(rng.uniform(5, 200), 2),       # unit_cost
            rng.choice([30, 50, 80, 100]),        # safety_stock_default
        ))
    return rows


def gen_inventory(rng, skus):
    """30天×3仓×50SKU 库存快照；每 (仓,SKU) 埋一个走势剖面（升/降/平），供走势/对比题。"""
    rows = []
    for wh, _, _ in WAREHOUSES:
        for idx, sku in enumerate(skus):
            sid = sku[0]
            base = rng.randint(80, 400)
            profile = rng.choice(["rising", "falling", "stable"])
            slope = {"rising": rng.uniform(2, 8), "falling": -rng.uniform(2, 8), "stable": 0.0}[profile]
            # SKU-001 华东仓强制强升（对应产品 J1：周转 32→41 的归因主角）
            if sid == "SKU-001" and wh == "WH-EAST":
                base, slope = 150, 6.0
            for d in DATES:
                day_idx = (d - DATES[0]).days
                noise = rng.randint(-15, 15)
                qty = max(0, round(base + slope * day_idx + noise))
                rows.append((d.isoformat(), wh, sid, qty))
    return rows


def gen_orders(rng, skus):
    """~5千订单；SKU-041..050 滞销不下单 → 这些 (仓,SKU) 无销量，周转天数无定义（无数据组）。"""
    sellable = [s for s in skus if int(s[0].split("-")[1]) <= 40]
    cost = {s[0]: s[4] for s in skus}
    rows = []
    for i in range(N_ORDERS):
        sku = rng.choice(sellable)
        sid = sku[0]
        wh = rng.choice(WAREHOUSES)[0]
        d = rng.choice(DATES)
        qty = rng.randint(1, 20)
        price = round(float(cost[sid]) * rng.uniform(1.2, 2.0), 2)
        amount = round(qty * price, 2)
        status = rng.choices(["completed", "shipped", "paid", "cancelled"], weights=[60, 20, 15, 5])[0]
        rows.append((f"ORD-{i + 1:06d}", d.isoformat(), sid, wh, qty, price, amount, status))
    return rows


def write_csv(name, header, rows):
    path = OUT / f"{name}.csv"
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return path


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_pg(tables):
    """灌 platform PG：先 TRUNCATE 再 COPY，幂等可重跑。本地开发口令 postgres/opsintel。"""
    conn = psycopg.connect("postgresql://postgres:opsintel@127.0.0.1:5432/opsintel_platform")
    try:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE warehouse, sku, inventory_snapshot, orders CASCADE")
            for table, path in tables:
                with path.open("rb") as f:
                    with cur.copy(f"COPY {table} FROM STDIN WITH (FORMAT CSV, HEADER true)") as copy:
                        copy.write(f.read())
        conn.commit()
    finally:
        conn.close()


def main():
    rng = random.Random(SEED)
    skus = gen_sku(rng)
    inv = gen_inventory(rng, skus)
    orders = gen_orders(rng, skus)

    tables = [
        ("warehouse", write_csv("warehouse", ["warehouse_id", "name", "region"], WAREHOUSES)),
        ("sku", write_csv("sku", ["sku_id", "name", "category", "unit", "unit_cost", "safety_stock_default"], skus)),
        ("inventory_snapshot", write_csv("inventory_snapshot", ["snapshot_date", "warehouse_id", "sku_id", "qty"], inv)),
        ("orders", write_csv("orders", ["order_id", "order_date", "sku_id", "warehouse_id", "qty", "unit_price", "amount", "status"], orders)),
    ]

    # 冻结清单：seed/参考日/行数/每表哈希 → 评测集与标准答案锚定这份快照
    manifest = {
        "seed": SEED,
        "reference_date": REFERENCE_DATE.isoformat(),
        "days": DAYS,
        "date_range": [DATES[0].isoformat(), DATES[-1].isoformat()],
        "counts": {"warehouse": len(WAREHOUSES), "sku": len(skus), "inventory_snapshot": len(inv), "orders": len(orders)},
        "sha256": {name: sha256(path) for name, path in tables},
        "note": "SKU-041..050 滞销无订单；SKU-001 华东仓库存强升（J1 归因主角）",
    }
    (OUT / "freeze.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    load_pg(tables)
    print(f"[E1] 生成并灌库完成：{manifest['counts']}")
    print(f"[E1] 冻结清单：{OUT / 'freeze.json'}")
    print(f"[E1] 参考日 {REFERENCE_DATE}，区间 {manifest['date_range']}")


if __name__ == "__main__":
    main()