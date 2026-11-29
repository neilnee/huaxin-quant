"""Wide-index ETF shares and estimated subscriptions for capital observation."""

from __future__ import annotations

import json
import re
import sqlite3
from bisect import bisect_right
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from scripts.data.market_data_store import DB_PATH as MARKET_DB


GROUPS = {
    "沪深300": "510300 510310 510330 510360 510380 515660 159919",
    "中证500": "510500 512500 512510 159922",
    "中证1000": "512100 516300 560010 560110 159633 159845",
    "科创50": "588000 588050 588060 588080 588090 588180 588870",
    "创业板指": "159908 159915 159952 159971 159977",
}
ANCHORS = (
    ("2024年初修复", "2024-02-05", "2024-02-08"),
    ("2024年9月政策转折", "2024-09-23", "2024-10-08"),
    ("2025年4月压力期", "2025-04-07", "2025-04-11"),
    ("年末至次年年中", "2025-12-31", "2026-06-30"),
    ("2026年11月反攻", "2026-11-26", "2026-11-27"),
)
WINDOWS = (1, 3, 5, 20)
CODES = tuple(code for group in GROUPS.values() for code in group.split())
# Listing date confirmed by the SSE listing notice for 588870.
LISTED_FROM = {"588870": "2025-01-27"}
SSE = "https://query.sse.com.cn/commonQuery.do"
SZSE = "https://www.szse.cn/api/report/ShowReport/data"
NAV = "https://api.fund.eastmoney.com/f10/lsjz"
NAV_HISTORY = "https://fund.eastmoney.com/pingzhongdata/"


def trade_dates(target, count=21):
    with closing(sqlite3.connect(f"file:{MARKET_DB}?mode=ro", uri=True)) as conn:
        rows = conn.execute(
            "SELECT DISTINCT trade_date FROM daily_bars WHERE trade_date<=? ORDER BY trade_date DESC LIMIT ?",
            (target, count),
        ).fetchall()
    return [row[0] for row in reversed(rows)]


def connect(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS etf_shares (
            code TEXT, day TEXT, name TEXT, shares INTEGER, source TEXT, fetched TEXT,
            PRIMARY KEY (code, day)
        );
        CREATE TABLE IF NOT EXISTS etf_nav (
            code TEXT, day TEXT, nav TEXT, event TEXT, source TEXT, fetched TEXT,
            PRIMARY KEY (code, day)
        );
        CREATE TABLE IF NOT EXISTS etf_week_end (
            day TEXT PRIMARY KEY
        );
        CREATE TABLE IF NOT EXISTS etf_data_gaps (
            code TEXT, day TEXT, field TEXT,
            PRIMARY KEY (code, day, field)
        );
    """)
    return conn


def track_data_gaps(conn, dates):
    """Keep prior-day missing inputs visible beyond the normal retry window."""
    tables = {"shares": "etf_shares", "nav": "etf_nav"}
    with conn:
        for field, table in tables.items():
            for day in dates[:-1]:
                present = {code for code, in conn.execute(f"SELECT code FROM {table} WHERE day=?", (day,))}
                missing = [(code, day, field) for code in CODES
                           if code not in present and day >= LISTED_FROM.get(code, day)]
                conn.executemany("INSERT OR IGNORE INTO etf_data_gaps VALUES (?,?,?)", missing)
            conn.execute(f"""
                DELETE FROM etf_data_gaps WHERE field=? AND EXISTS (
                    SELECT 1 FROM {table} AS observed
                    WHERE observed.code=etf_data_gaps.code AND observed.day=etf_data_gaps.day
                )
            """, (field,))


def data_quality(conn, target):
    rows = conn.execute(
        "SELECT code, day, field FROM etf_data_gaps WHERE day<? ORDER BY day, code, field", (target,)
    ).fetchall()
    if not rows:
        return {"overdue": []}
    calendar = trade_dates(target, 2000)
    overdue = []
    for code, day, field in rows:
        age = len(calendar) - bisect_right(calendar, day)
        if code in CODES and age >= 2:
            overdue.append({"code": code, "date": day, "field": field, "trade_days": age})
    return {"overdue": overdue}


def query(url, params, referer):
    request = Request(url + "?" + urlencode(params), headers={
        "Referer": referer, "User-Agent": "Mozilla/5.0",
    })
    with urlopen(request, timeout=6) as response:
        return json.load(response)


def sh_rows(day):
    payload = query(SSE, {
        "isPagination": "false", "STAT_DATE": day,
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
    }, "https://www.sse.com.cn/")
    return [
        (row["SEC_CODE"], row["STAT_DATE"], row["SEC_NAME"], row["TOT_VOL"])
        for row in payload["result"] if row["SEC_CODE"] in CODES
    ]


def sz_rows(code, start, end):
    params = {
        "SHOWTYPE": "JSON", "CATALOGID": "scsj_fund_jjgm", "TABKEY": "tab1",
        "jjlb": "ETF", "txtStart": start, "txtEnd": end, "txtDm": code,
    }
    page = 1
    while True:
        payload = query(SZSE, {**params, "PAGENO": page}, "https://www.szse.cn/")[0]
        if payload.get("error"):
            raise ValueError(payload["error"])
        for row in payload["data"]:
            if row["fund_code"].strip() != code or not start <= row["size_date"] <= end:
                raise ValueError("深交所返回产品或日期不匹配")
            yield code, row["size_date"], row["security_short_name"], row["current_size"]
        if page >= int(payload["metadata"]["pagecount"]):
            break
        page += 1


def nav_rows(code, start, end):
    page = 1
    seen = set()
    while True:
        payload = query(NAV, {
            "fundCode": code, "pageIndex": page, "pageSize": 20, "startDate": start, "endDate": end,
        }, "https://fundf10.eastmoney.com/")
        if payload.get("ErrCode"):
            raise ValueError(payload.get("ErrMsg"))
        rows = (payload["Data"] or {}).get("LSJZList", [])
        for row in rows:
            day = row["FSRQ"]
            if day in seen or not start <= day <= end:
                raise ValueError(f"{code} 净值日期重复或超出请求范围")
            seen.add(day)
            value = Decimal(row["DWJZ"]) if row["DWJZ"] else Decimal(0)
            if value.is_finite() and value > 0:
                yield code, day, str(value), " ".join(
                    row.get(field) or "" for field in ("FHFCZ", "FHFCBZ", "FHSP")
                ).strip()
        if len(seen) >= int(payload.get("TotalCount") or 0) or len(rows) < 20:
            break
        page += 1


def refresh_nav_history(conn, target):
    start = conn.execute("SELECT MIN(day) FROM etf_shares WHERE day <= ?", (target,)).fetchone()[0]
    if not start:
        return ["无份额记录，无法确定净值回补窗口"]
    zone = ZoneInfo("Asia/Shanghai")
    fetched = datetime.now(zone).isoformat(timespec="seconds")
    errors = []
    for code in CODES:
        source = f"{NAV_HISTORY}{code}.js"
        try:
            request = Request(source, headers={"User-Agent": "Mozilla/5.0"})
            with urlopen(request, timeout=10) as response:
                body = response.read().decode("utf-8-sig")
            match = re.search(r"var\s+Data_netWorthTrend\s*=\s*(\[.*?\]);", body, re.S)
            identity = re.search(r'var\s+fS_code\s*=\s*["\x27](\d{6})["\x27]', body)
            if not match or not identity or identity[1] != code:
                raise ValueError("净值源缺少序列或基金代码不符")
            rows = []
            for row in json.loads(match[1], parse_float=Decimal):
                day = datetime.fromtimestamp(row["x"] / 1000, zone).date().isoformat()
                nav = row["y"]
                if start <= day <= target and nav is not None and Decimal(nav).is_finite() and nav > 0:
                    rows.append((code, day, str(nav), str(row.get("unitMoney") or ""), source, fetched))
            if not rows:
                raise ValueError("区间内无单位净值")
            with conn:
                conn.executemany("INSERT OR IGNORE INTO etf_nav VALUES (?,?,?,?,?,?)", rows)
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError) as exc:
            errors.append(f"净值历史 {code}: {exc}")
    return errors


def refresh(conn, dates, *, anchors=False, today=None, shares_only=False):
    if not dates:
        return []
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    today = today or now.date().isoformat()
    fetched = now.isoformat(timespec="seconds")
    errors = []
    historical = sorted({day for _, *pair in ANCHORS for day in pair if day <= dates[-1]}) if anchors else []

    def save(label, fetch, insert, transform):
        try:
            rows = [transform(row) for row in fetch()]
            with conn:
                conn.executemany(insert, rows)
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError, IndexError) as exc:
            errors.append(f"{label}: {exc}")

    for day in sorted(set(dates) | set(historical)):
        save(f"上交所 {day}", lambda: (row for row in sh_rows(day) if row[1] == day),
             "INSERT OR REPLACE INTO etf_shares VALUES (?,?,?,?,?,?)",
             lambda row: share_record(row, SSE, fetched))

    for code in CODES:
        intervals = [(dates[0], dates[-1]), *((day, day) for day in historical if day < dates[0])]
        for start, end in intervals:
            if code.startswith("15") and start < today:
                save(f"深交所 {code} {start}", lambda: (row for row in sz_rows(code, start, end) if row[1] < today),
                     "INSERT OR REPLACE INTO etf_shares VALUES (?,?,?,?,?,?)",
                     lambda row: share_record(row, SZSE, fetched))
            if not shares_only:
                save(f"净值 {code} {start}", lambda: nav_rows(code, start, end),
                     "INSERT OR REPLACE INTO etf_nav VALUES (?,?,?,?,?,?)",
                     lambda row: (*row, NAV, fetched))
    return errors


def share_record(row, source, fetched):
    code, day, name, raw = row
    shares = Decimal(raw.replace(",", "")) * 10000
    if not shares.is_finite() or shares < 0 or shares != shares.to_integral_value():
        raise ValueError(f"{code} {day} 份额无效")
    return code, day, name, int(shares), source, fetched


def week_key(day):
    year, week, _ = date.fromisoformat(day).isocalendar()
    return year, week


def refresh_weekly(conn, start, end):
    """Fetch actual exchange snapshots at the last trading day of each week."""
    errors = []
    fetched = datetime.now(ZoneInfo("Asia/Shanghai")).isoformat(timespec="seconds")
    ranges = []
    current = date.fromisoformat(start)
    last = date.fromisoformat(end)
    while current <= last:
        stop = min(last, current + timedelta(days=125))
        ranges.append((current.isoformat(), stop.isoformat()))
        current = stop + timedelta(days=1)

    def sz_history(code):
        for first, final in ranges:
            try:
                yield from list(sz_rows(code, first, final))
            except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
                errors.append(f"深交所 {code} {first}: {exc}")

    calendar_code = "159915"
    calendar = list(sz_history(calendar_code))
    week_ends = {}
    for _, day, _, _ in sorted(calendar, key=lambda row: row[1]):
        week_ends[week_key(day)] = day
    selected = set(week_ends.values())
    if not selected:
        return errors + ["周频回补未取得交易日样本"]
    with conn:
        conn.executemany("INSERT OR IGNORE INTO etf_week_end VALUES (?)", [(day,) for day in selected])

    def store(rows, source):
        records = [share_record(row, source, fetched) for row in rows if row[1] in selected]
        with conn:
            conn.executemany("INSERT OR REPLACE INTO etf_shares VALUES (?,?,?,?,?,?)", records)

    for code in CODES:
        if code.startswith("15"):
            try:
                store(calendar if code == calendar_code else sz_history(code), SZSE)
            except (ValueError, ArithmeticError) as exc:
                errors.append(f"深交所 {code}: {exc}")
    for day in sorted(selected):
        try:
            store(sh_rows(day), SSE)
        except (OSError, ValueError, KeyError, TypeError, ArithmeticError, IndexError) as exc:
            errors.append(f"上交所 {day}: {exc}")
    return errors


def window(days, values, length, field="amount"):
    recent = days[-length:]
    available = [values[day] for day in recent if day in values]
    total = sum(available) if available else None
    return {field: float(total) if field == "amount" and total is not None else total,
            "available": len(available), "expected": length}


def group_windows(products, key, field):
    totals = {}
    for length in WINDOWS:
        period = str(length)
        cells = [product[key][period] for product in products]
        values = [cell[field] for cell in cells if cell[field] is not None]
        totals[period] = {field: sum(values) if values else None,
                          "available": sum(cell["available"] for cell in cells),
                          "expected": sum(cell["expected"] for cell in cells)}
    return totals


def amount_intervals(groups, daily, weekly, records, navs, events):
    if not daily:
        return
    sampling = [day for day in weekly if day < daily[0]] + daily
    for group in groups:
        codes = [product["code"] for product in group["products"]]
        intervals = []
        for start, end in zip(sampling, sampling[1:]):
            amounts = []
            expected = 0
            for code in codes:
                if end < LISTED_FROM.get(code, sampling[0]):
                    continue
                expected += 1
                old, new = records.get((code, start)), records.get((code, end))
                prior_nav, nav = navs.get((code, start)), navs.get((code, end))
                if old is None or new is None or prior_nav is None or nav is None:
                    continue
                if bisect_right(events[code], end) != bisect_right(events[code], start):
                    continue
                if old and abs(nav / prior_nav - 1) > Decimal(".25") and abs(new / old - 1) > .25:
                    if (new - old) * (nav - prior_nav) < 0:
                        continue
                amounts.append((new - old) * prior_nav)
            intervals.append({
                "start": start, "end": end, "method": "daily" if start >= daily[0] else "weekly",
                "amount": float(sum(amounts)) if amounts and len(amounts) == expected else None,
                "available": len(amounts), "expected": expected,
            })
        group["amount_intervals"] = intervals


def share_timeline(conn, target, groups):
    first = conn.execute("SELECT MIN(day) FROM etf_shares WHERE day <= ?", (target,)).fetchone()[0]
    if not first:
        return []
    days = [day for day in trade_dates(target, 2000) if day >= first]
    daily = days[-85:]
    weekly = [row[0] for row in conn.execute("SELECT day FROM etf_week_end WHERE day<=? ORDER BY day", (target,))]
    if weekly and days:
        weeks = {week_key(day): day for day in weekly if day < daily[0]}
        for day in days:
            if weekly[-1] < day < daily[0]:
                weeks[week_key(day)] = day
        historical_anchors = {day for _, *pair in ANCHORS for day in pair if first <= day < daily[0]}
        days = sorted(set(weeks.values()) | historical_anchors | set(daily))
        weekly = sorted(weeks.values())
    elif days and first < days[0]:
        # Keep earlier official snapshots at their historical position even if
        # the local calendar starts later. Empty weekdays preserve chart gaps.
        beginning = date.fromisoformat(first)
        missing_span = (date.fromisoformat(days[0]) - beginning).days
        earlier = (beginning + timedelta(days=offset) for offset in range(missing_span))
        days = [day.isoformat() for day in earlier if day.weekday() < 5] + days
    records = {(code, day): amount for code, day, amount in conn.execute(
        "SELECT code, day, shares FROM etf_shares WHERE day BETWEEN ? AND ?", (first, target)
    )}
    navs = {}
    events = {code: [] for code in CODES}
    for code, day, nav, event in conn.execute(
        "SELECT code, day, nav, event FROM etf_nav WHERE day BETWEEN ? AND ? ORDER BY day", (first, target)
    ):
        navs[code, day] = Decimal(nav)
        if code in events and any(word in (event or "") for word in ("折算", "拆分", "合并")):
            events[code].append(day)
    for group in groups:
        products = group["products"]
        for product in products:
            code = product["code"]
            listed = LISTED_FROM.get(code, first)
            product["series"] = [
                records.get((code, day)) if day >= listed else None
                for day in days
            ]
        group["series"] = []
        group["series_coverage"] = []
        group["asset_series"] = []
        for index, day in enumerate(days):
            active = [product for product in products if day >= LISTED_FROM.get(product["code"], first)]
            values = [product["series"][index] for product in active]
            available = sum(value is not None for value in values)
            group["series"].append(sum(values) if values and available == len(values) else None)
            group["series_coverage"].append([available, len(values)])
            unit_navs = [navs.get((product["code"], day)) for product in active]
            group["asset_series"].append(
                float(sum(amount * nav for amount, nav in zip(values, unit_navs)))
                if group["series"][-1] is not None and all(nav is not None for nav in unit_navs) else None
            )
    amount_intervals(groups, daily, weekly, records, navs, events)
    return days


def context(conn, dates):
    days = dates[1:]
    if not dates:
        return {"groups": [], "anchors": []}
    target = dates[-1]
    anchors = [(label, start, end) for label, start, end in ANCHORS if end <= target]
    wanted = sorted(set(dates) | {day for _, *pair in anchors for day in pair})
    placeholders = ",".join("?" for _ in wanted)
    shares = {(code, day): (name, value) for code, day, name, value in conn.execute(
        f"SELECT code, day, name, shares FROM etf_shares WHERE day IN ({placeholders})", wanted
    )}
    navs = {(code, day): (Decimal(value), event) for code, day, value, event in conn.execute(
        f"SELECT code, day, nav, event FROM etf_nav WHERE day IN ({placeholders})", wanted
    )}
    groups = []
    for name, codes in GROUPS.items():
        products = []
        anchor_values = [[] for _ in anchors]
        for code in codes.split():
            values = {}
            share_changes = {}
            flagged = []
            for prior, day in zip(dates, days):
                old = shares.get((code, prior))
                new = shares.get((code, day))
                prior_nav = navs.get((code, prior))
                current_nav = navs.get((code, day))
                if old is None or new is None:
                    continue
                if current_nav and (any(word in (current_nav[1] or "") for word in ("折算", "拆分", "合并"))
                                    or (prior_nav and old[1] and new[1] and abs(current_nav[0] / prior_nav[0] - 1) > Decimal(".25")
                                        and abs(new[1] / old[1] - 1) > .25
                                        and (new[1] - old[1]) * (current_nav[0] - prior_nav[0]) < 0)):
                    flagged.append(day)
                    continue
                share_changes[day] = new[1] - old[1]
                if prior_nav:
                    values[day] = share_changes[day] * prior_nav[0]
            latest_day = next((day for day in reversed(dates) if (code, day) in shares), None)
            latest = shares.get((code, latest_day), (code, None))
            comparisons = []
            for index, (_, start, end) in enumerate(anchors):
                old, new = shares.get((code, start)), shares.get((code, end))
                base_nav = navs.get((code, start))
                if old and new and old[1] and base_nav and not any(start < day <= end for day in flagged):
                    anchor_values[index].append(((new[1] - old[1]) * base_nav[0], old[1] * base_nav[0]))
                comparable = old and new and old[1] and not any(start < day <= end for day in flagged)
                comparisons.append({"start": old[1] if old else None, "end": new[1] if new else None,
                                    "change": float(Decimal(new[1] - old[1]) / old[1]) if comparable else None})
            products.append({"code": code, "name": latest[0], "shares": latest[1], "shares_date": latest_day,
                             "flows": {str(length): window(days, values, length) for length in WINDOWS},
                             "share_flows": {str(length): window(days, share_changes, length, "shares") for length in WINDOWS},
                             "anchors": comparisons, "review_dates": flagged})
        groups.append({"name": name, "flows": group_windows(products, "flows", "amount"),
                       "share_flows": group_windows(products, "share_flows", "shares"),
                       "products": products, "anchors": [
            {"change": float(sum(change for change, _ in pairs) / sum(base for _, base in pairs)) if pairs else None,
             "available": len(pairs), "expected": len(products)}
            for pairs in anchor_values
        ]})
    return {"date": target, "groups": groups, "anchors": anchors, "series_unit": "shares",
            "timeline": share_timeline(conn, target, groups),
            "historical_frequency": "weekly" if conn.execute(
                "SELECT 1 FROM etf_week_end WHERE day <= ? LIMIT 1", (target,)
            ).fetchone() else None}
