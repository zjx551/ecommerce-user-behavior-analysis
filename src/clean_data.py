"""数据清洗：通用规则识别四类脏数据，逐条记录剔除原因。

判定顺序（每行只记一个原因，顺序即优先级）：
1. missing_value（空值/无效值）：user_id、product_id、event_type、
   event_time、amount 任一为空，或 id/时间/金额无法解析，
   或 event_type 不在 {browse, favorite, cart, purchase} 内；
2. future_time（未来时间）：event_time 晚于观察窗口结束
   （2025-03-30 23:59:59，窗口定义见 config.py）；
3. orphan_dimension（维表失联）：user_id 不在用户维表，
   或 product_id 不在商品维表；
4. duplicate（重复）：业务键 (user_id, product_id, event_type,
   event_time, amount) 与此前已保留行完全相同，保留首次出现行。

规则不依赖任何植入标记或特定 ID，对真实数据同样适用。
"""

import csv
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from .config import DATA_DIR, EVENT_TYPES, WINDOW_END_DT

REASON_LABELS = {
    "missing_value": "空值/无效值",
    "future_time": "未来时间",
    "orphan_dimension": "维表失联",
    "duplicate": "重复",
}
REASON_ORDER = ["duplicate", "missing_value", "future_time", "orphan_dimension"]

TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def load_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def load_dimensions(data_dir=DATA_DIR):
    """读取用户/商品维表，返回 (users 列表, products 列表)，
    id 与价格已转成数值类型。"""
    data_dir = Path(data_dir)
    users = []
    for row in load_csv(data_dir / "users.csv"):
        users.append({
            "user_id": int(row["user_id"]),
            "gender": row["gender"],
            "age_group": row["age_group"],
            "city_tier": int(row["city_tier"]),
            "registration_date": row["registration_date"],
            "channel": row["channel"],
        })
    products = []
    for row in load_csv(data_dir / "products.csv"):
        products.append({
            "product_id": int(row["product_id"]),
            "category": row["category"],
            "brand": row["brand"],
            "base_price": float(row["base_price"]),
        })
    return users, products


def _classify(row, user_ids, product_ids, seen_keys):
    """返回 (reason_code 或 None, 解析后的事件 dict 或 None)。"""
    fields = {k: (row.get(k) or "").strip() for k in
              ("user_id", "product_id", "event_type", "event_time", "amount")}
    if any(v == "" for v in fields.values()):
        return "missing_value", None
    if fields["event_type"] not in EVENT_TYPES:
        return "missing_value", None
    try:
        user_id = int(fields["user_id"])
        product_id = int(fields["product_id"])
        amount = float(fields["amount"])
        event_time = datetime.strptime(fields["event_time"], TIME_FORMAT)
    except ValueError:
        return "missing_value", None
    if event_time > WINDOW_END_DT:
        return "future_time", None
    if user_id not in user_ids or product_id not in product_ids:
        return "orphan_dimension", None
    key = (user_id, product_id, fields["event_type"], event_time, amount)
    if key in seen_keys:
        return "duplicate", None
    seen_keys.add(key)
    event = {
        "event_id": int(row["event_id"]),
        "user_id": user_id,
        "product_id": product_id,
        "event_type": fields["event_type"],
        "event_time": event_time,
        "amount": amount,
    }
    return None, event


def clean_events(raw_rows, users, products):
    """清洗原始事件行。返回 dict：
    clean（解析后的干净事件列表）、removed（原始字段 + 原因）、
    reason_counts（Counter）、raw_count。"""
    user_ids = {u["user_id"] for u in users}
    product_ids = {p["product_id"] for p in products}
    seen_keys = set()
    clean, removed = [], []
    reason_counts = Counter()
    for row in raw_rows:
        reason, event = _classify(row, user_ids, product_ids, seen_keys)
        if reason is None:
            clean.append(event)
        else:
            reason_counts[reason] += 1
            removed.append({
                "event_id": row["event_id"],
                "user_id": row.get("user_id", ""),
                "product_id": row.get("product_id", ""),
                "event_type": row.get("event_type", ""),
                "event_time": row.get("event_time", ""),
                "amount": row.get("amount", ""),
                "reason_code": reason,
                "reason_label": REASON_LABELS[reason],
            })
    return {
        "clean": clean,
        "removed": removed,
        "reason_counts": reason_counts,
        "raw_count": len(raw_rows),
    }


def load_and_clean(data_dir=DATA_DIR):
    data_dir = Path(data_dir)
    users, products = load_dimensions(data_dir)
    raw_rows = load_csv(data_dir / "raw_events.csv")
    result = clean_events(raw_rows, users, products)
    result["users"] = users
    result["products"] = products
    return result


def build_analysis_tables(clean, users, products):
    """构建用户、商品、行为三张分析表（行为表 = 清洗后事件 + 类目）。

    用户表覆盖维表全部用户（含未活跃者，行为字段为 0/空）；
    商品表覆盖维表全部商品。漏斗阶段与 RFM 分群在 pipeline 中
    由 metrics 结果回填到用户表。"""
    category_of = {p["product_id"]: p["category"] for p in products}

    behavior_rows = [{
        "event_id": e["event_id"],
        "user_id": e["user_id"],
        "product_id": e["product_id"],
        "category": category_of[e["product_id"]],
        "event_type": e["event_type"],
        "event_time": e["event_time"].strftime(TIME_FORMAT),
        "event_date": e["event_time"].date().isoformat(),
        "amount": f"{e['amount']:.2f}",
    } for e in sorted(clean, key=lambda e: (e["event_time"], e["event_id"]))]

    user_agg = defaultdict(lambda: {
        "event_count": 0, "browse_count": 0, "favorite_count": 0,
        "cart_count": 0, "purchase_count": 0, "total_spend": 0.0,
        "active_dates": set(), "first_time": None, "last_time": None,
        "last_purchase_date": None,
    })
    product_agg = defaultdict(lambda: {
        "event_count": 0, "browse_count": 0, "favorite_count": 0,
        "cart_count": 0, "purchase_count": 0, "revenue": 0.0,
        "browse_users": set(), "purchase_users": set(),
    })
    for e in clean:
        ua = user_agg[e["user_id"]]
        ua["event_count"] += 1
        ua[f"{e['event_type']}_count"] += 1
        ua["active_dates"].add(e["event_time"].date())
        if ua["first_time"] is None or e["event_time"] < ua["first_time"]:
            ua["first_time"] = e["event_time"]
        if ua["last_time"] is None or e["event_time"] > ua["last_time"]:
            ua["last_time"] = e["event_time"]
        if e["event_type"] == "purchase":
            ua["total_spend"] += e["amount"]
            pdate = e["event_time"].date()
            if ua["last_purchase_date"] is None or pdate > ua["last_purchase_date"]:
                ua["last_purchase_date"] = pdate
        pa = product_agg[e["product_id"]]
        pa["event_count"] += 1
        pa[f"{e['event_type']}_count"] += 1
        if e["event_type"] == "browse":
            pa["browse_users"].add(e["user_id"])
        if e["event_type"] == "purchase":
            pa["revenue"] += e["amount"]
            pa["purchase_users"].add(e["user_id"])

    user_rows = []
    for u in sorted(users, key=lambda x: x["user_id"]):
        ua = user_agg.get(u["user_id"])
        if ua is None:
            user_rows.append({
                **u, "is_active": 0, "first_active_date": "",
                "last_active_date": "", "active_days": 0, "event_count": 0,
                "browse_count": 0, "favorite_count": 0, "cart_count": 0,
                "purchase_count": 0, "total_spend": "0.00",
                "last_purchase_date": "",
            })
        else:
            dates = sorted(ua["active_dates"])
            user_rows.append({
                **u, "is_active": 1,
                "first_active_date": dates[0].isoformat(),
                "last_active_date": dates[-1].isoformat(),
                "active_days": len(dates),
                "event_count": ua["event_count"],
                "browse_count": ua["browse_count"],
                "favorite_count": ua["favorite_count"],
                "cart_count": ua["cart_count"],
                "purchase_count": ua["purchase_count"],
                "total_spend": f"{ua['total_spend']:.2f}",
                "last_purchase_date": (ua["last_purchase_date"].isoformat()
                                       if ua["last_purchase_date"] else ""),
            })

    product_rows = []
    for p in sorted(products, key=lambda x: x["product_id"]):
        pa = product_agg.get(p["product_id"])
        if pa is None:
            product_rows.append({
                **p, "base_price": f"{p['base_price']:.2f}", "event_count": 0,
                "browse_count": 0, "favorite_count": 0, "cart_count": 0,
                "purchase_count": 0, "browse_users": 0, "purchase_users": 0,
                "revenue": "0.00",
            })
        else:
            product_rows.append({
                **p, "base_price": f"{p['base_price']:.2f}",
                "event_count": pa["event_count"],
                "browse_count": pa["browse_count"],
                "favorite_count": pa["favorite_count"],
                "cart_count": pa["cart_count"],
                "purchase_count": pa["purchase_count"],
                "browse_users": len(pa["browse_users"]),
                "purchase_users": len(pa["purchase_users"]),
                "revenue": f"{pa['revenue']:.2f}",
            })

    return {
        "user_rows": user_rows,
        "product_rows": product_rows,
        "behavior_rows": behavior_rows,
    }
