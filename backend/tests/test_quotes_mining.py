"""报价的进一步挖掘：扣掉各家平时贵贱后的分歧、换档、近月特别贵、报价自相矛盾、行业汇总、券商对比、改券商名、解禁和公告。不联网。"""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from sixiang.quotes import analysis as A

from .conftest import login_as_admin
from .test_picks import DAYS, app  # noqa: F401  复用同一份小行情
from .test_quotes import _q, long_book


def q(date, broker, code, fee, tenor=3, strike=100, kind="stock"):
    return {"date": date, "broker": broker, "code": code, "name": code, "kind": kind, "strike": strike, "tenor": tenor, "fee": fee, "cap": None}


def frame(rows) -> pd.DataFrame:
    return A.mark_floor(pd.DataFrame(rows))


def many(n=150, lo=0.04, hi=0.12):
    """n 只票，中间价从 lo 到 hi 均匀铺开（价位不同，才能测分段）。"""
    return [(f"sz{100000 + i}", lo + (hi - lo) * i / (n - 1)) for i in range(n)]


# ---------------------------------------------------------------- 券商分歧
def test_split_ignores_house_level_and_slope():
    """乙整体比甲贵 20%，而且越贵的票贵得越多（坡度不同）：这些都不算分歧；只有单独偏离的那只算。"""
    rows = []
    for i, (code, base) in enumerate(many()):
        slope = 1.1 + 0.2 * i / 149                       # 乙：便宜的票贵 10%，贵的票贵 30%
        rows += [q("d", "甲", code, base), q("d", "乙", code, base * slope)]
    rows += [q("d", "甲", "sh600000", 0.08), q("d", "乙", "sh600000", 0.08 * 2.4)]      # 单独偏离
    t = frame(rows)
    lv = A.broker_levels(t).set_index("broker")
    assert lv.loc["乙", "level"] > 1.05 > 0.96 > lv.loc["甲", "level"] and lv.loc["乙", "high"] > lv.loc["乙", "low"]     # 看得出坡度
    split = [a for a in A.detect(t, {}, pd.DataFrame()) if a["type"] == "split"]
    assert [a["code"] for a in split] == ["sh600000"] and split[0]["outlier"] is None            # 两家时不说谁偏
    assert "扣掉各家在这个价位平时的贵贱后" in split[0]["text"]


def test_split_names_outlier_with_three_brokers_and_skips_small_overlap():
    rows = []
    for code, base in many():
        rows += [q("d", "甲", code, base), q("d", "乙", code, base * 1.1), q("d", "丙", code, base * 0.95)]
    rows += [q("d", "甲", "sh600000", 0.08), q("d", "乙", "sh600000", 0.088), q("d", "丙", "sh600000", 0.15)]
    # 丁只和别家共同报了 3 只：水平算不准，按原价比
    rows += [q("d", "丁", code, base * 1.2) for code, base in many()[:3]]
    t = frame(rows)
    lv = A.broker_levels(t).set_index("broker")
    assert not lv.loc["丁", "used"] and lv.loc["丁", "level"] == 1.0 and lv.loc["丙", "used"]
    split = {a["code"]: a for a in A.detect(t, {}, pd.DataFrame()) if a["type"] == "split"}
    assert set(split) == {"sh600000"} and split["sh600000"]["outlier"] == "丙" and "丙 偏得最多，比其他几家贵" in split["sh600000"]["text"]


# ---------------------------------------------------------------- 券商对比
def test_broker_compare_counts_cheapest_on_raw_price_and_tiers():
    rows = []
    for i, (code, base) in enumerate(many(120)):
        rows += [q("d", "甲", code, base), q("d", "乙", code, base * (0.9 if i < 30 else 1.1))]     # 乙在 30 只上更便宜
    rows += [q("d", "甲", f"sz2{i:05d}", 0.05) for i in range(12)]                                  # 甲有一档 12 只报价完全一样（只有甲报）
    rows += [q("d", "甲", f"sz3{i:05d}", 0.02) for i in range(9)]                                   # 保底价：不算一档，也不比谁便宜
    c = {r["broker"]: r for r in A.broker_compare(frame(rows))}
    assert (c["甲"]["cheapest"], c["乙"]["cheapest"], c["甲"]["compared"]) == (90, 30, 120)
    assert c["甲"]["tiered"] == 12 and c["乙"]["tiered"] == 0 and c["甲"]["codes"] == 141
    assert [x["tenor"] for x in c["乙"]["levels"]] == [3] and c["乙"]["levels"][0]["used"]


# ---------------------------------------------------------------- 换档、近月特别贵、报价自相矛盾
def test_tier_change_but_not_floor_move():
    tier_a = [f"sz1{i:05d}" for i in range(12)]
    tier_b = [f"sz2{i:05d}" for i in range(12)]
    floor = [f"sz3{i:05d}" for i in range(10)]
    def book(date, moved_fee, floor_fee):
        rows = [q(date, "甲", c, 0.045, tenor=1) for c in tier_a] + [q(date, "甲", c, 0.048, tenor=1) for c in tier_b]
        rows += [q(date, "甲", c, floor_fee, tenor=1) for c in floor]
        return rows + [q(date, "甲", "sh600000", moved_fee, tenor=1)]
    prev, today = frame(book("d1", 0.045, 0.0260)), frame(book("d2", 0.048, 0.0266))    # 600000 从 4.5% 那档换到 4.8% 那档；保底价整体上调
    got = [a for a in A.detect(today, {"甲": prev}, pd.DataFrame()) if a["type"] == "tier"]
    assert [a["code"] for a in got] == ["sh600000"] and "从 4.50% 那一档换到了 4.80% 那一档" in got[0]["text"]
    moves = A.sector_moves(today, {"甲": prev}, {})
    assert moves[0]["floor"] == {"prev": pytest.approx(0.026), "now": pytest.approx(0.0266)}


def test_near_month_is_relative_to_the_brokers_own_term_structure():
    rows = []
    for i in range(40):                                    # 这家一般：1 个月折合的波动率是 3 个月的 1.06 倍（每只票波动不同，免得被当成保底价）
        v = 0.30 + 0.002 * i
        rows += [q("d", "甲", f"sz1{i:05d}", A.bs_call(v * 1.06, 1 / 12), tenor=1), q("d", "甲", f"sz1{i:05d}", A.bs_call(v, 3 / 12), tenor=3)]
    rows += [q("d", "甲", "sh600000", A.bs_call(0.60, 1 / 12), tenor=1), q("d", "甲", "sh600000", A.bs_call(0.40, 3 / 12), tenor=3)]
    got = [a for a in A.detect(frame(rows), {}, pd.DataFrame()) if a["type"] == "near"]
    assert [a["code"] for a in got] == ["sh600000"]
    assert got[0]["near"] == pytest.approx(1.5, abs=0.01) and got[0]["base"] == pytest.approx(1.06, abs=0.01) and "这家一般是 1.06 倍" in got[0]["text"]
    assert A.atm_iv(A.bs_call(0.37, 0.25), 3) == pytest.approx(0.37, abs=1e-9)          # 平值的解析解和定价公式对得上


def test_odd_quotes_calendar_and_strike():
    rows = [q("d", "甲", "sz000001", 0.050, tenor=1), q("d", "甲", "sz000001", 0.048, tenor=3),                 # 期限更长反而便宜
            q("d", "甲", "sh600000", 0.050, tenor=3), q("d", "甲", "sh600000", 0.056, tenor=3, strike=105),     # 行权价更高反而贵
            q("d", "甲", "sh600519", 0.0500, tenor=1), q("d", "甲", "sh600519", 0.0496, tenor=3)]               # 只差 0.04 个百分点，不算
    got = {a["code"]: a for a in A.detect(frame(rows), {}, pd.DataFrame()) if a["type"] == "odd"}
    assert set(got) == {"sz000001", "sh600000"}
    assert "3 个月报 4.80%，比 1 个月的 5.00% 还便宜" in got["sz000001"]["text"] and "105% 行权价报 5.60%，比 100% 的 5.00% 还贵" in got["sh600000"]["text"]


# ---------------------------------------------------------------- 行业汇总
def test_sector_moves_flags_whole_sector_pullback():
    elec = [f"sz1{i:05d}" for i in range(20)]
    food = [f"sz2{i:05d}" for i in range(20)]
    bank = [f"sz3{i:05d}" for i in range(20)]
    sectors = {**dict.fromkeys(elec, "电子"), **dict.fromkeys(food, "食品饮料"), **dict.fromkeys(bank, "银行")}
    was = {c: 0.05 + 0.0001 * i for i, c in enumerate(elec + food + bank)}
    prev = frame([q("d1", "甲", c, f, tenor=1) for c, f in was.items()])
    today = frame([q("d2", "甲", c, was[c], tenor=1) for c in elec[:4]]                  # 电子撤了 16 / 20
                  + [q("d2", "甲", c, was[c] * 1.2, tenor=1) for c in food]              # 食品饮料全部涨价 20%
                  + [q("d2", "甲", c, was[c], tenor=1) for c in bank])                   # 银行没动
    m = A.sector_moves(today, {"甲": prev}, sectors)[0]
    by = {s["sector"]: s for s in m["sectors"]}
    assert m["overall"]["dropped"] == 16 and m["prev_date"] == "d1" and m["floor"] is None
    assert by["电子"]["flags"] == ["dropped"] and by["电子"]["dropped_rate"] == 0.8
    assert by["食品饮料"]["flags"] == ["raised"] and by["食品饮料"]["raised"] == 20 and by["银行"]["flags"] == []
    assert m["sectors"][0]["flags"]                                                     # 有提示的行业排前面


# ---------------------------------------------------------------- 接口：改券商名、事件、卡片上的行业提示
def test_api_rename_events_and_compare(app, monkeypatch):  # noqa: F811
    c = TestClient(app)
    login_as_admin(c)
    svc = app.state.quotes
    up = lambda broker, date, rows: c.post("/api/quotes/upload", params={"broker": broker, "date": date}, content=long_book(rows))   # noqa: E731
    row = lambda code, name, m1, m3: [code, name, "van", "100%", m1, "", m3, "", "", 500]                                         # noqa: E731
    assert up("某券商", DAYS[2], [row("000001.SZ", "甲股份", "3.00%", "6.00%"), row("600000.SH", "乙股份", "4.00%", "7.00%")]).status_code == 200
    assert up("某券商", DAYS[3], [row("000001.SZ", "甲股份", "6.00%", "6.20%")]).status_code == 200            # 近月猛涨；乙停报
    assert up("国君", DAYS[3], [row("000001.SZ", "甲股份", "3.10%", "6.10%")]).status_code == 200

    # 改名：历史两份一起改；撞名不让改
    assert c.post("/api/quotes/rename", json={"old": "某券商", "new": "国君"}).status_code == 422
    assert c.post("/api/quotes/rename", json={"old": "没有这家", "new": "x"}).status_code == 404
    assert c.post("/api/quotes/rename", json={"old": "某券商", "new": "华泰"}).json() == {"ok": True, "days": 2}
    d = c.get("/api/quotes").json()
    assert {b["broker"] for b in d["brokers"]} == {"华泰", "国君"} and {x["broker"] for x in d["compare"]} == {"华泰", "国君"}
    assert next(b for b in d["brokers"] if b["broker"] == "华泰")["prev_date"] == DAYS[2]        # 改名后还接得上它上一份
    assert d["sectors"][0]["broker"] == "华泰" and d["sectors"][0]["overall"]["dropped"] == 1 and not d["events_synced"]
    comp = {x["broker"]: x for x in d["compare"]}
    assert comp["国君"]["cheapest"] == 1 and comp["华泰"]["cheapest"] == 0 and comp["华泰"]["compared"] == 1      # 3 个月：6.10% 比 6.20% 便宜
    near = [a for a in d["anomalies"] if a["type"] == "near"]
    assert not near                                                # 一家只有一只票，没有“一般水平”可比：rel = 1

    # 事件：假的 iFinD。解禁来自问财，公告只给“近月特别贵”的票查
    monkeypatch.setattr(A, "NEAR_RATIO", 0.99)                     # 让上面那只票算“近月特别贵”，好测公告
    asked = []

    class Client:
        def call(self, endpoint, body):
            asked.append(body["codes"])
            return {"tables": [{"table": {"reportDate": ["2026-11-18"], "reportTitle": ["股票交易异常波动的公告"], "pdfURL": ["u"]}}]}
    monkeypatch.setattr("sixiang.picks.wencai.ask", lambda client, question: {
        "股票代码": ["000001.SZ", "600519.SH", "000001.SZ"], "解禁日期": ["2026-12-05", "2026-12-08", "2027-02-20"],
        "实际解禁比例": [12.5, 30.0, 4.0], "解禁股类型": ["定向增发机构配售股份", "首发原股东限售股份", "股权激励限售股份"]})
    svc._ifind = lambda: Client()
    r = svc.sync_events(DAYS[3])
    assert r["ok"] and r["unlocks"] == 3 and r["notices"] >= 1 and "000001.SZ" in asked
    d = c.get("/api/quotes").json()
    assert d["events_synced"] and [(u["code"], u["value"]) for u in d["unlocks"]] == [("sz000001", 12.5)]      # 只列有报价的票、一个月内的
    near = next(a for a in d["anomalies"] if a["type"] == "near" and a["code"] == "sz000001")
    assert "一个月内有解禁 12.5%（12-05）" in near["text"] and "股票交易异常波动的公告" in near["text"]
    s = c.get("/api/quotes/stock/sz000001").json()
    assert [u["event_date"] for u in s["unlocks"]] == ["2026-12-05", "2027-02-20"]
    v3 = next(v for v in s["vols"] if v["tenor"] == 3)
    assert (v3["best_broker"], v3["next_broker"], v3["next_fee"]) == ("国君", "华泰", 0.062)
    assert c.get("/api/quotes/jobs").json()["events"]["ok"] is True


# ---------------------------------------------------------------- 期权费异动三档
def _book(date, broker, fees: dict[str, float], tenor=1, cap=None):
    return [{"date": date, "broker": broker, "code": c, "name": c, "kind": "stock", "strike": 100, "tenor": tenor, "fee": f, "cap": None, "quota": cap} for c, f in fees.items()]


def _signal_day():
    base = {f"sz{i:06d}": 0.04 + i * 0.0005 for i in range(1, 41)}            # 40 只票，价格各不相同（没有保底价）
    a, b, c = "sz000001", "sz000002", "sz000003"
    up = lambda fees, **more: {k: round(v * 1.02, 6) for k, v in fees.items()} | more   # noqa: E731  这家整体涨 2%
    today = (_book("d2", "甲", up(base, **{a: base[a] + 0.016, b: base[b] + 0.010, c: base[c] + 0.008}))
             + _book("d2", "乙", base | {b: base[b] + 0.009, c: base[c] + 0.007})
             + _book("d2", "丙", base | {c: base[c] + 0.007})
             + _book("d2", "丁", base))                                                   # 和上一份完全一样
    prev = {x: A.mark_floor(pd.DataFrame(_book("d1", x, base))) for x in "甲乙丙丁"}
    return A.mark_floor(pd.DataFrame(today)), prev, (a, b, c)


def test_signal_tiers_subtract_broker_move_and_grade():
    today, prev, (a, b, c) = _signal_day()
    day = A.day_hits(today, prev)
    info = {x["broker"]: x for x in day["brokers"]}
    assert info["甲"]["base"] == pytest.approx(0.02, abs=1e-4) and not info["甲"]["unchanged"] and not info["甲"]["systemic"]
    assert info["丁"]["unchanged"] and not info["乙"]["unchanged"]
    assert not [h for h in day["hits"] if h["code"] not in (a, b, c)]              # 整体涨的 2% 被扣掉了，别的票不算
    got = {s["code"]: s for s in A.grade(day, [])}
    assert (got[a]["level"], got[b]["level"], got[c]["level"]) == ("obs", "watch", "high")       # 一家 / 两家 / 三家
    assert len(got[c]["brokers"]) == 3 and "扣掉这家当天整体调价" in got[a]["text"]
    # 降档：有原因的降一档，观察不排除、只标弱
    flags = {b: [{"key": "spot", "text": "x"}], a: [{"key": "vol_state", "text": "y"}]}
    low = {s["code"]: s for s in A.grade(day, [], flags)}
    assert (low[b]["level"], low[b]["raw_level"]) == ("obs", "watch") and low[a]["level"] == "obs" and low[a]["weak"] and not low[b]["weak"]
    # 反复出现：已经到关注、前一个报价日也出现过 → 高置信
    again = {s["code"]: s for s in A.grade(day, [{b: 0.004}])}
    assert again[b]["level"] == "high" and again[b]["days"] == 2 and again[a]["level"] == "obs"


def test_signal_systemic_broker_and_quota():
    base = {f"sz{i:06d}": 0.04 + i * 0.0005 for i in range(1, 41)}
    jump = base | {k: v + 0.02 for k, v in list(base.items())[:5]}                # 40 只里 5 只大涨：整体收紧，不逐只定级
    today = A.mark_floor(pd.DataFrame(_book("d2", "甲", jump, cap=500) + _book("d2", "乙", base, cap=500)))
    today.loc[(today.broker == "乙") & (today.code == "sz000009"), "quota"] = 0     # 乙把一只票的额度降到 0
    prev = {x: A.mark_floor(pd.DataFrame(_book("d1", x, base, cap=500))) for x in "甲乙"}
    day = A.day_hits(today, prev)
    assert {x["broker"]: x["systemic"] for x in day["brokers"]} == {"甲": True, "乙": False}
    assert day["hits"] == [] and [(q["code"], q["cap"], q["cap_p"]) for q in day["quota"]] == [("sz000009", 0.0, 500.0)]
    s = A.grade(day, [])
    assert [(x["code"], x["level"]) for x in s] == [("sz000009", "obs")] and "额度从 500 万变成 0 万（没有额度了）" in s[0]["text"]


def test_cheap_rich_relative_to_brokers_own_level():
    rows = [_q("d2", "甲", f"sz1{i:05d}", A.bs_call(0.45, 0.25) + i * 1e-5) for i in range(A.REL_MIN)]      # 甲整体报得贵：1.5 倍
    rows += [_q("d2", "甲", "sz000001", A.bs_call(0.30, 0.25)), _q("d2", "甲", "sz000002", A.bs_call(0.63, 0.25))]
    today = A.mark_floor(pd.DataFrame(rows))
    rv = pd.DataFrame({3: {r["code"]: 0.30 for r in rows}})
    got = {a["code"]: a for a in A.detect(today, {}, rv) if a["type"] in ("cheap", "rich")}
    assert set(got) == {"sz000001", "sz000002"}                                  # 1.5 倍在甲是正常水平，不算贵
    assert got["sz000001"]["type"] == "cheap" and got["sz000001"]["value"] == pytest.approx(1.0 / 1.5, abs=0.01)
    assert got["sz000002"]["type"] == "rich" and got["sz000002"]["base"] == pytest.approx(1.5, abs=0.01)


# ---------------------------------------------------------------- 额度表
def _quota_book(sheets: dict[str, list[list]]) -> bytes:
    import io

    import openpyxl
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title)
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_parse_quota_sheets_alone_and_inside_quote_book():
    from sixiang.quotes.parse import parse_workbook
    alone = parse_workbook(_quota_book({"A股": [["标的代码", "标的名称", "所在交易所", "参考额度（万）"], ["000002.SZ", "万科A", "深交所", 500]],
                                         "ETF": [["标的代码", "标的名称", "参考额度（万）"], ["159338.SZ", "中证A500ETF国泰", "5,000"], ["510050.SH", "x", None]]}))
    assert alone["rows"] == [] and alone["caps"] == {"sz000002": 500.0, "sz159338": 5000.0} and alone["quota_sheets"] == ["A股", "ETF"]
    both = parse_workbook(_quota_book({
        "香草看涨报价": [["普通看涨"], ["证券代码", "证券简称", "1M（100call）", "3M（100call）"], ["000001.SZ", "甲股份", 0.03, 0.06]],
        "7095": [["证券代码", "证券简称", "3M报价", "6M报价", "额度"], ["000001.SZ", "甲股份", 0.3, 0.31, 1000], ["000002.SZ", "乙股份", "-", "-", 0]]}))
    assert len(both["rows"]) == 2 and both["sheets"] == ["香草看涨报价"]            # “7095”分页的报价不是香草看涨，不读
    assert both["caps"] == {"sz000001": 1000.0, "sz000002": 0.0} and both["quota_sheets"] == ["7095"]


def test_quota_upload_marks_dropped_quota_as_signal(app):  # noqa: F811
    c = TestClient(app)
    login_as_admin(c)
    book = long_book([["000001.SZ", "甲股份", "van", "100%", "3.00%", "", "6.00%", "", "", 500],
                      ["600000.SH", "乙股份", "van", "100%", "4.00%", "", "7.00%", "", "", 500]])
    head = ["标的代码", "标的名称", "参考额度（万）"]
    up = lambda content, **p: c.post("/api/quotes/upload", params={"broker": "甲证券", **p}, content=content)   # noqa: E731
    # 额度表可以先传（这时这家当天还没有报价）
    r = up(_quota_book({"A股": [head, ["000001.SZ", "甲股份", 500], ["600000.SH", "乙股份", 500]]}), filename=f"7095标的列表 {DAYS[2]}.xlsx").json()
    assert (r["quota"], r["quota_only"], r["count"], r["has_quotes"]) == (2, True, 0, False)
    assert up(book, date=DAYS[2]).status_code == 200 and up(book, date=DAYS[3]).status_code == 200
    d = c.get("/api/quotes").json()
    assert d["signals"] == [] and [(b["quota"], b["quota_prev"]) for b in d["brokers"]] == [(False, True)]     # 今天还没传额度表：不比
    # 第二天的额度表里没有乙股份了 → 算没有额度
    r = up(_quota_book({"A股": [head, ["000001.SZ", "甲股份", 500]]}), date=DAYS[3]).json()
    assert r["quota_only"] and r["has_quotes"]
    d = c.get("/api/quotes").json()
    assert [(s["code"], s["level"], s["quota"][0]["cap"], s["quota"][0]["cap_p"]) for s in d["signals"]] == [("sh600000", "obs", 0.0, 500.0)]
    assert "没有额度了" in d["signals"][0]["text"] and d["brokers"][0]["quota"]
    s = c.get("/api/quotes/stock/sh600000").json()
    assert {q["quota"] for q in s["quotes"]} == {0.0} and s["signals"][0]["level"] == "obs"
    # 报价重传不会把额度冲掉；删掉这一天，额度也一起删
    assert up(book, date=DAYS[3]).status_code == 200 and len(c.get("/api/quotes").json()["signals"]) == 1
    assert c.post("/api/quotes/remove", json={"date": DAYS[3], "broker": "甲证券"}).status_code == 200
    assert up(book, date=DAYS[3]).status_code == 200 and c.get("/api/quotes").json()["signals"] == []


def test_stored_result_served_first_then_refreshed(app):  # noqa: F811
    """算好的结果存在库里：重启后直接读；有新报价时先给上次的结果（标 refreshing），后台算完再换成新的。"""
    import time

    from fastapi.testclient import TestClient

    from sixiang.quotes.service import QuoteService

    from .conftest import login_as_admin
    from .test_picks import DAYS

    c = TestClient(app)
    login_as_admin(c)
    svc = app.state.quotes
    book = long_book([["000001.SZ", "甲股份", "van", "100%", "3.00%", "", "6.00%", "", "", 500]])
    assert c.post("/api/quotes/upload", params={"broker": "甲证券", "date": DAYS[3]}, content=book).status_code == 200
    first = c.get("/api/quotes").json()
    assert first["codes"] == 1 and not first.get("refreshing")
    key, saved = svc.store.load_result(DAYS[3])
    assert saved["codes"] == 1 and key.startswith(DAYS[3])

    fresh = QuoteService(svc.store, svc.market, svc.etf)          # 相当于服务重启：内存里什么都没有
    calls = []
    real = fresh._compute
    fresh._compute = lambda d, k: calls.append(d) or real(d, k)
    assert fresh.day(DAYS[3])["codes"] == 1 and calls == []       # 直接读库，不重算

    fresh.background = True
    two = long_book([["000001.SZ", "甲股份", "van", "100%", "3.00%", "", "6.00%", "", "", 500],
                     ["600000.SH", "乙股份", "van", "100%", "4.00%", "", "7.00%", "", "", 500]])
    fresh.upload(two, "x.xlsx", "乙证券", DAYS[3], "测试")
    got = fresh.day(DAYS[3])
    assert got["refreshing"] is True and got["codes"] == 1        # 先给旧的
    for _ in range(100):
        if not fresh._running and not fresh.day(DAYS[3]).get("refreshing"):
            break
        time.sleep(0.1)
    done = fresh.day(DAYS[3])
    assert done["codes"] == 2 and not done.get("refreshing") and fresh.card()["refreshing"] is False
    assert svc.store.load_result(DAYS[3])[1]["codes"] == 2

    assert fresh.store.remove(DAYS[3], "甲证券") and fresh.store.remove(DAYS[3], "乙证券")
    assert svc.store.load_result(DAYS[3]) is None                 # 这天的报价删光了，结果也不留
