"""模拟数据生成器（固定种子，字节级可复现）。

设计思路（详见 README「数据模拟设计」）：
- 用户维表 6,600 人，其中 6,100 人在观察窗口内活跃、500 人未活跃；
- 活跃用户按潜在行为类型分配：仅浏览 / 收藏未加购 / 加购未购买 / 付费，
  付费用户再按 6 种潜在客群（与 RFM 分群一一对应）分配购买频次、
  客单价区间与最近购买时间——这是模拟时植入的结构，分析代码并不知情，
  RFM 分群完全由清洗后数据的 R/F/M 评分规则算出；
- 每位活跃用户先定首次活跃日与 D1/D7 是否回访，再定其余活跃日，
  所有事件只落在活跃日上，因此留存率由回访标记精确决定；
- 基础事件（漏斗链、回访日浏览、购买）生成后，剩余事件量按用户
  活跃度权重以最大余数法分配为额外浏览/收藏/加购，凑满清洗后总量；
- 最后注入四类脏数据（重复/空值/未来时间/维表失联），与干净事件
  混合洗牌后统一编号，得到原始事件表。

全部随机数来自同一个 random.Random(SEED)，输出排序与格式固定，
因此重复运行生成的文件字节完全一致（测试以 SHA-256 校验）。
"""

import bisect
import csv
import hashlib
import math
import random
from datetime import date, datetime, time, timedelta
from pathlib import Path

from .config import DATA_DIR, WINDOW_START

SEED = 20250301

# --- 规模参数 -------------------------------------------------------------
N_USERS_DIM = 6600          # 用户维表人数（含未活跃）
N_ACTIVE_USERS = 6100       # 观察窗口内活跃人数（= 漏斗浏览人数）
N_PRODUCTS = 1200           # 商品维表件数
CLEAN_EVENT_TARGET = 96559  # 清洗后事件数（生成器凑满，分析代码不知情）
DIRTY_COUNTS = {            # 注入的四类脏数据条数，合计 1,158
    "duplicate": 312,       # 重复：与某条干净事件业务字段完全相同
    "missing_value": 287,   # 空值：必填字段之一为空
    "future_time": 264,     # 未来时间：事件时间晚于观察窗口结束
    "orphan_dimension": 295,  # 维表失联：user_id 或 product_id 不在维表
}

# --- 活跃用户潜在行为类型（人数） -----------------------------------------
# 收藏人数 = 1365 + 531 + 349 = 2,245；加购人数 = 531 + 349 = 880；
# 付费人数 = 349。漏斗各步转化率由此决定，分析代码按时间顺序独立计算。
ROLE_COUNTS = {
    "browse_only": 3855,    # 仅浏览
    "favorite_only": 1365,  # 收藏未加购
    "cart_only": 531,       # 加购未购买
}

# 付费用户潜在客群：人数、购买频次范围、单笔金额带（元）、
# 最近购买类型（recent=窗口最后 3 天 / old=窗口第 9~13 天前结束）、
# 首次活跃日范围（距窗口首日的天数，0 起）。
# 金额带与频次的组合使各客群总消费 M 形成可分档的区间，
# RFM 的 M 阈值（见 metrics.py）据此把客群分开；这属于植入结构，
# README 与面试说明中均如实披露。
PAYING_GROUPS = {
    # 重要保持：近期、高频、高额
    "important_keep": dict(count=40, freq=(7, 10), amount_band=(800, 1500),
                           recency="recent", first_day=(0, 14)),
    # 重要发展：近期、低频、高额（1 笔时买高价商品，2 笔时金额带下移，
    # 保证总消费仍落在高额档）
    "important_develop": dict(count=35, freq=(1, 2), amount_band=None,
                              recency="recent", first_day=(0, 22)),
    # 重要挽留：久未购买、高频、中高额
    "important_winback": dict(count=34, freq=(6, 7), amount_band=(550, 850),
                              recency="old", first_day=(0, 3)),
    # 一般保持：近期、高频、低额
    "general_keep": dict(count=50, freq=(6, 8), amount_band=(70, 160),
                         recency="recent", first_day=(0, 14)),
    # 一般发展：近期、低频、低额
    "general_develop": dict(count=50, freq=(1, 2), amount_band=(70, 200),
                            recency="recent", first_day=(0, 22)),
    # 低价值客户：久未购买、低频、低额
    "low_value": dict(count=140, freq=(1, 2), amount_band=(50, 180),
                      recency="old", first_day=(0, 6)),
}

# D1/D7 回访标记组合（人数）：D1 回访 = 420+916，D7 回访 = 420+379，
# 分母为全部 6,100 名活跃用户（队列均有完整观察期）。
RETENTION_MARKS = {
    "both": 420,     # D1 与 D7 都回访
    "d1_only": 916,  # 仅 D1 回访
    "d7_only": 379,  # 仅 D7 回访
    "neither": 4385,  # 都不回访
}

# 商品类目：(类目, 件数, 基础价下限, 基础价上限, 品牌前缀)
CATEGORIES = [
    ("电子产品", 220, 499, 4999, "电子品牌"),
    ("服饰", 200, 79, 899, "服饰品牌"),
    ("家居", 180, 59, 1299, "家居品牌"),
    ("美妆", 160, 49, 699, "美妆品牌"),
    ("食品", 180, 9, 199, "食品品牌"),
    ("运动", 120, 99, 1499, "运动品牌"),
    ("母婴", 80, 39, 599, "母婴品牌"),
    ("图书", 60, 19, 129, "图书品牌"),
]

WINDOW_DAYS = 30           # 观察窗口天数
FIRST_DAY_MAX = 22         # 首次活跃日最晚为窗口第 23 天（保证 D7 可观察）


def _weighted_choice(rng, items, cum_weights):
    """按累积权重抽一个元素。"""
    x = rng.random() * cum_weights[-1]
    return items[bisect.bisect_left(cum_weights, x)]


def _cum_weights(weights):
    total, out = 0.0, []
    for w in weights:
        total += w
        out.append(total)
    return out


class ProductCatalog:
    """商品目录：维表字段 + 内部热度权重（不落表）与各类抽样池。"""

    def __init__(self, rng):
        self.products = []
        pid = 0
        for category, count, lo, hi, brand_prefix in CATEGORIES:
            for _ in range(count):
                pid += 1
                # 基础价在类目价格带内对数均匀分布
                price = round(math.exp(rng.uniform(math.log(lo), math.log(hi))), 2)
                self.products.append({
                    "product_id": pid,
                    "category": category,
                    "brand": f"{brand_prefix}{rng.randint(1, 24):02d}",
                    "base_price": price,
                })
        assert len(self.products) == N_PRODUCTS
        # 热度：名次随机打乱后按幂律衰减，少数商品承接大部分浏览
        ranks = list(range(1, N_PRODUCTS + 1))
        rng.shuffle(ranks)
        self._popularity = {p["product_id"]: rank ** -0.5
                            for p, rank in zip(self.products, ranks)}
        self._pool_cache = {}

    def _pool(self, key, predicate):
        if key not in self._pool_cache:
            items = [p for p in self.products if predicate(p)]
            cum = _cum_weights([self._popularity[p["product_id"]] for p in items])
            self._pool_cache[key] = (items, cum)
        return self._pool_cache[key]

    def pick_popular(self, rng):
        items, cum = self._pool("all", lambda p: True)
        return _weighted_choice(rng, items, cum)

    def pick_in_category(self, rng, category):
        items, cum = self._pool(("cat", category),
                                lambda p: p["category"] == category)
        return _weighted_choice(rng, items, cum)

    def pick_in_price_band(self, rng, band):
        lo, hi = band
        items, cum = self._pool(("band", lo, hi),
                                lambda p: lo <= p["base_price"] <= hi)
        return _weighted_choice(rng, items, cum)


def _day_to_date(day_index):
    return WINDOW_START + timedelta(days=day_index)


def _random_time(rng, day_index, hour_lo, hour_hi):
    return datetime.combine(
        _day_to_date(day_index),
        time(rng.randint(hour_lo, hour_hi), rng.randint(0, 59), rng.randint(0, 59)),
    )


class EventBuilder:
    """收集干净事件，保证业务键 (user, product, type, time, amount) 不重复，
    这样清洗时不会误删干净事件，重复类脏数据条数也精确可控。"""

    def __init__(self):
        self.events = []  # (user_id, product_id, event_type, datetime, amount)
        self._keys = set()

    def add(self, user_id, product_id, event_type, when, amount=0.0):
        amount = round(amount, 2)
        while (user_id, product_id, event_type, when, amount) in self._keys:
            when += timedelta(seconds=1)
        self._keys.add((user_id, product_id, event_type, when, amount))
        self.events.append((user_id, product_id, event_type, when, amount))


def _amount_band(group_key, spec, freq):
    if group_key == "important_develop":
        return (1500, 2100) if freq == 1 else (800, 1400)
    return spec["amount_band"]


def _purchase_days(rng, group_key, spec, freq, first_day, forbidden_days):
    """为付费用户排购买日：最近购买日落在客群的 recency 区间内，
    其余购买日散布在首次活跃日至最近购买日之间；
    避开“不应回访”的 D1/D7 日，以免污染留存标记。"""
    if spec["recency"] == "recent":
        last_candidates = [d for d in (27, 28, 29) if d not in forbidden_days]
        last_day = rng.choice(last_candidates)
        pool = [d for d in range(first_day, 27) if d not in forbidden_days]
        others = rng.sample(pool, freq - 1) if freq > 1 else []
    else:  # old：最后一笔购买不晚于窗口第 13 天（day_index 12）
        if group_key == "important_winback":
            last_candidates = [d for d in (11, 12) if d not in forbidden_days]
        else:
            last_candidates = [d for d in range(8, 13) if d not in forbidden_days]
        last_day = rng.choice(last_candidates)
        pool = [d for d in range(first_day, last_day) if d not in forbidden_days]
        others = rng.sample(pool, freq - 1) if freq > 1 else []
    return sorted(others + [last_day])


def _extra_active_days(rng, role, first_day):
    """除首次日与 D1/D7 标记日之外的额外活跃日个数（按角色分布）。"""
    if role == "browse_only":
        k = rng.choices([0, 1, 2, 3, 4, 5, 6, 8],
                        weights=[18, 22, 20, 16, 11, 7, 4, 2])[0]
    elif role == "favorite_only":
        k = rng.choices([0, 1, 2, 3, 4, 5, 6, 8, 10],
                        weights=[10, 16, 20, 20, 14, 9, 6, 3, 2])[0]
    elif role == "cart_only":
        k = rng.choices([1, 2, 3, 4, 5, 6, 8, 10, 12],
                        weights=[8, 14, 18, 20, 16, 11, 7, 4, 2])[0]
    else:  # 付费用户
        k = rng.choices([2, 3, 4, 5, 6, 8, 10, 12],
                        weights=[10, 16, 20, 20, 15, 10, 6, 3])[0]
    pool = [d for d in range(first_day + 2, WINDOW_DAYS) if d != first_day + 7]
    return rng.sample(pool, min(k, len(pool)))


def _build_users_and_events(rng, catalog):
    """生成用户维表行与全部干净事件。"""
    user_ids = list(range(1, N_USERS_DIM + 1))
    shuffled = user_ids[:]
    rng.shuffle(shuffled)
    active_ids = shuffled[:N_ACTIVE_USERS]
    inactive_ids = shuffled[N_ACTIVE_USERS:]

    # 角色分配：按 ROLE_COUNTS 与 PAYING_GROUPS 的人数依次切分
    roles = {}
    cursor = 0
    for role, count in ROLE_COUNTS.items():
        for uid in active_ids[cursor:cursor + count]:
            roles[uid] = role
        cursor += count
    for group_key, spec in PAYING_GROUPS.items():
        for uid in active_ids[cursor:cursor + spec["count"]]:
            roles[uid] = group_key
        cursor += spec["count"]
    assert cursor == N_ACTIVE_USERS

    # D1/D7 回访标记：打乱后依次分配给活跃用户（与角色近似独立）
    marks = []
    for mark, count in RETENTION_MARKS.items():
        marks.extend([mark] * count)
    rng.shuffle(marks)
    mark_of = dict(zip(active_ids, marks))

    category_names = [c[0] for c in CATEGORIES]
    category_weights = [c[1] for c in CATEGORIES]

    builder = EventBuilder()
    user_context = {}   # uid -> dict(role, first_day, active_days, preferred)
    first_day_of = {}

    for uid in active_ids:
        role = roles[uid]
        is_paying = role in PAYING_GROUPS
        if is_paying:
            lo, hi = PAYING_GROUPS[role]["first_day"]
            first_day = rng.randint(lo, hi)
        else:
            # 非付费用户首次活跃日略向后倾斜（模拟获客增长），上限保证 D7 可观察
            weights = [1 + 0.03 * d for d in range(FIRST_DAY_MAX + 1)]
            first_day = rng.choices(range(FIRST_DAY_MAX + 1), weights=weights)[0]
        first_day_of[uid] = first_day
        mark = mark_of[uid]
        d1_flag = mark in ("both", "d1_only")
        d7_flag = mark in ("both", "d7_only")
        forbidden = set()
        if not d1_flag:
            forbidden.add(first_day + 1)
        if not d7_flag:
            forbidden.add(first_day + 7)

        active_days = {first_day}
        if d1_flag:
            active_days.add(first_day + 1)
        if d7_flag:
            active_days.add(first_day + 7)
        active_days.update(_extra_active_days(rng, role, first_day))

        preferred = rng.choices(category_names, weights=category_weights)[0]

        # 漏斗链商品：付费用户选其金额带内商品（首笔购买即买该商品），
        # 其余用户按偏好类目/热度选。
        freq = None
        band = None
        if is_paying:
            spec = PAYING_GROUPS[role]
            freq = rng.randint(*spec["freq"])
            band = _amount_band(role, spec, freq)
            chain_product = catalog.pick_in_price_band(rng, band)
        elif rng.random() < 0.45:
            chain_product = catalog.pick_in_category(rng, preferred)
        else:
            chain_product = catalog.pick_popular(rng)

        # 漏斗链事件：首次活跃日上午依次浏览→收藏→加购，时间严格递增
        builder.add(uid, chain_product["product_id"], "browse",
                    _random_time(rng, first_day, 9, 9))
        if role != "browse_only":
            builder.add(uid, chain_product["product_id"], "favorite",
                        _random_time(rng, first_day, 11, 11))
        if role not in ("browse_only", "favorite_only"):
            builder.add(uid, chain_product["product_id"], "cart",
                        _random_time(rng, first_day, 13, 13))

        # 购买事件（仅付费用户）：首笔买链上商品，其余在金额带内选品；
        # 金额 = 商品基础价 × [0.95, 1.05] 的成交系数。
        if is_paying:
            spec = PAYING_GROUPS[role]
            purchase_days = _purchase_days(rng, role, spec, freq,
                                           first_day, forbidden)
            active_days.update(purchase_days)
            for i, pday in enumerate(purchase_days):
                product = (chain_product if i == 0
                           else catalog.pick_in_price_band(rng, band))
                if pday == first_day:
                    when = _random_time(rng, pday, 15, 15)
                else:
                    when = _random_time(rng, pday, 9, 21)
                amount = product["base_price"] * rng.uniform(0.95, 1.05)
                builder.add(uid, product["product_id"], "purchase", when, amount)

        # 回访日浏览：每个非首次活跃日至少一条浏览，保证“活跃”成立
        for day in sorted(active_days):
            if day == first_day:
                continue
            product = (catalog.pick_in_category(rng, preferred)
                       if rng.random() < 0.45 else catalog.pick_popular(rng))
            builder.add(uid, product["product_id"], "browse",
                        _random_time(rng, day, 8, 22))

        user_context[uid] = {
            "role": role,
            "first_day": first_day,
            "active_days": sorted(active_days),
            "preferred": preferred,
        }

    # --- 额外事件填充：凑满清洗后总量 -----------------------------------
    # 权重 = 角色基础活跃度 × 活跃天数 × 对数正态扰动，最大余数法精确分配。
    remaining = CLEAN_EVENT_TARGET - len(builder.events)
    assert remaining > 0, "基础事件已超过目标总量，请调小活跃天数分布"
    role_base = {"browse_only": 1.0, "favorite_only": 1.4, "cart_only": 1.9}
    weights = {}
    for uid in active_ids:
        ctx = user_context[uid]
        base = role_base.get(ctx["role"], 2.6)
        weights[uid] = base * len(ctx["active_days"]) * rng.lognormvariate(0, 0.45)
    total_weight = sum(weights.values())
    quotas = {uid: remaining * weights[uid] / total_weight for uid in active_ids}
    extra_counts = {uid: int(quotas[uid]) for uid in active_ids}
    leftover = remaining - sum(extra_counts.values())
    by_remainder = sorted(active_ids,
                          key=lambda u: quotas[u] - extra_counts[u], reverse=True)
    for uid in by_remainder[:leftover]:
        extra_counts[uid] += 1

    # 额外事件类型构成：只给已到达相应漏斗阶段的用户加收藏/加购，
    # 不新增购买（付费人数与频次由客群参数决定）。
    type_mix = {
        "browse_only": [("browse", 1.0)],
        "favorite_only": [("browse", 0.90), ("favorite", 0.10)],
        "cart_only": [("browse", 0.85), ("favorite", 0.08), ("cart", 0.07)],
    }
    paying_mix = [("browse", 0.88), ("favorite", 0.06), ("cart", 0.06)]

    for uid in active_ids:
        ctx = user_context[uid]
        mix = type_mix.get(ctx["role"], paying_mix)
        types = [t for t, _ in mix]
        probs = [p for _, p in mix]
        for _ in range(extra_counts[uid]):
            event_type = rng.choices(types, weights=probs)[0]
            day = rng.choice(ctx["active_days"])
            # 首次活跃日的额外事件放在傍晚，避免打乱漏斗链的时间顺序
            when = (_random_time(rng, day, 16, 22) if day == ctx["first_day"]
                    else _random_time(rng, day, 8, 22))
            product = (catalog.pick_in_category(rng, ctx["preferred"])
                       if rng.random() < 0.45 else catalog.pick_popular(rng))
            builder.add(uid, product["product_id"], event_type, when)

    assert len(builder.events) == CLEAN_EVENT_TARGET

    # --- 用户维表 ---------------------------------------------------------
    users = []
    for uid in user_ids:
        if uid in first_day_of:
            registration = _day_to_date(first_day_of[uid]) - timedelta(
                days=rng.randint(0, 120))
        else:
            registration = date(2025, 1, 1) + timedelta(days=rng.randint(0, 81))
        users.append({
            "user_id": uid,
            "gender": rng.choices(["F", "M"], weights=[52, 48])[0],
            "age_group": rng.choices(
                ["18-24", "25-34", "35-44", "45+"],
                weights=[30, 38, 20, 12])[0],
            "city_tier": rng.choices([1, 2, 3, 4], weights=[28, 32, 24, 16])[0],
            "registration_date": registration.isoformat(),
            "channel": rng.choices(
                ["organic", "ads", "social", "search", "referral"],
                weights=[34, 26, 18, 14, 8])[0],
        })
    return users, builder.events, active_ids


def _event_to_row(event):
    user_id, product_id, event_type, when, amount = event
    return {
        "user_id": str(user_id),
        "product_id": str(product_id),
        "event_type": event_type,
        "event_time": when.strftime("%Y-%m-%d %H:%M:%S"),
        "amount": f"{amount:.2f}",
    }


def _dirty_rows(rng, catalog, clean_events, active_ids):
    """按 DIRTY_COUNTS 注入四类脏数据；每行只带一种缺陷，
    使清洗分类与注入类型一一对应（分类规则本身是通用的，见 clean_data）。"""
    rows = []

    # 重复：原样复制随机抽取的干净事件（event_id 在混合后统一分配）
    for idx in rng.sample(range(len(clean_events)), DIRTY_COUNTS["duplicate"]):
        rows.append(_event_to_row(clean_events[idx]))

    # 空值：必填字段之一为空，其余字段合法
    blank_fields = (["user_id", "product_id", "event_type", "event_time"]
                    * (DIRTY_COUNTS["missing_value"] // 4 + 1))
    blank_fields = blank_fields[:DIRTY_COUNTS["missing_value"]]
    rng.shuffle(blank_fields)
    for blank in blank_fields:
        event_type = rng.choices(
            ["browse", "favorite", "cart", "purchase"],
            weights=[70, 12, 8, 10])[0]
        row = {
            "user_id": str(rng.choice(active_ids)),
            "product_id": str(catalog.pick_popular(rng)["product_id"]),
            "event_type": event_type,
            "event_time": _random_time(
                rng, rng.randint(0, WINDOW_DAYS - 1), 8, 22
            ).strftime("%Y-%m-%d %H:%M:%S"),
            "amount": (f"{rng.uniform(30, 1500):.2f}"
                       if event_type == "purchase" else "0.00"),
        }
        row[blank] = ""
        if blank == "event_type":
            row["amount"] = "0.00"
        rows.append(row)

    # 未来时间：事件时间在观察窗口结束之后（2025-04-01 至 04-15）
    for _ in range(DIRTY_COUNTS["future_time"]):
        event_type = rng.choices(
            ["browse", "favorite", "cart", "purchase"],
            weights=[70, 12, 8, 10])[0]
        when = datetime(2025, 4, 1) + timedelta(
            days=rng.randint(0, 14), hours=rng.randint(8, 22),
            minutes=rng.randint(0, 59), seconds=rng.randint(0, 59))
        rows.append({
            "user_id": str(rng.choice(active_ids)),
            "product_id": str(catalog.pick_popular(rng)["product_id"]),
            "event_type": event_type,
            "event_time": when.strftime("%Y-%m-%d %H:%M:%S"),
            "amount": (f"{rng.uniform(30, 1500):.2f}"
                       if event_type == "purchase" else "0.00"),
        })

    # 维表失联：一半 user_id 不在用户维表，一半 product_id 不在商品维表
    n_orphan = DIRTY_COUNTS["orphan_dimension"]
    for i in range(n_orphan):
        event_type = rng.choices(
            ["browse", "favorite", "cart", "purchase"],
            weights=[70, 12, 8, 10])[0]
        user_id = (900001 + i if i < (n_orphan + 1) // 2
                   else rng.choice(active_ids))
        product_id = (catalog.pick_popular(rng)["product_id"]
                      if i < (n_orphan + 1) // 2 else 900001 + i)
        rows.append({
            "user_id": str(user_id),
            "product_id": str(product_id),
            "event_type": event_type,
            "event_time": _random_time(
                rng, rng.randint(0, WINDOW_DAYS - 1), 8, 22
            ).strftime("%Y-%m-%d %H:%M:%S"),
            "amount": (f"{rng.uniform(30, 1500):.2f}"
                       if event_type == "purchase" else "0.00"),
        })
    return rows


def _write_csv(path, fieldnames, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def generate(output_dir=DATA_DIR, seed=SEED):
    """生成 users.csv / products.csv / raw_events.csv 到 output_dir，
    返回行数与各文件 SHA-256。"""
    rng = random.Random(seed)
    catalog = ProductCatalog(rng)
    users, clean_events, active_ids = _build_users_and_events(rng, catalog)
    dirty = _dirty_rows(rng, catalog, clean_events, active_ids)

    raw_rows = [_event_to_row(e) for e in clean_events] + dirty
    rng.shuffle(raw_rows)
    for i, row in enumerate(raw_rows, start=1):
        row["event_id"] = i

    output_dir = Path(output_dir)
    _write_csv(output_dir / "users.csv",
               ["user_id", "gender", "age_group", "city_tier",
                "registration_date", "channel"], users)
    _write_csv(output_dir / "products.csv",
               ["product_id", "category", "brand", "base_price"],
               [{**p, "base_price": f"{p['base_price']:.2f}"}
                for p in catalog.products])
    _write_csv(output_dir / "raw_events.csv",
               ["event_id", "user_id", "product_id", "event_type",
                "event_time", "amount"],
               [{k: row[k] for k in
                 ("event_id", "user_id", "product_id", "event_type",
                  "event_time", "amount")} for row in raw_rows])

    stats = {
        "users": len(users),
        "products": len(catalog.products),
        "clean_events": len(clean_events),
        "dirty_events": len(dirty),
        "raw_events": len(raw_rows),
        "sha256": {},
    }
    for name in ("users.csv", "products.csv", "raw_events.csv"):
        stats["sha256"][name] = hashlib.sha256(
            (output_dir / name).read_bytes()).hexdigest()
    return stats


if __name__ == "__main__":
    result = generate()
    print(f"生成完成：用户维表 {result['users']} 行，商品维表 "
          f"{result['products']} 行，原始事件 {result['raw_events']} 行"
          f"（干净 {result['clean_events']} + 脏数据 {result['dirty_events']}）")
    for name, digest in result["sha256"].items():
        print(f"  {name} sha256={digest}")
