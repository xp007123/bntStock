"""香草报价分析：几种表格式的解析、反推波动率、异常识别、接口（用户能看，管理员才能上传和管理）。全部不联网。"""
from __future__ import annotations

import io

import numpy as np
import openpyxl
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from sixiang.quotes import analysis as A
from sixiang.quotes.parse import QuoteFileError, date_from_name, norm_code, parse_workbook

from .conftest import login_as_admin
from .test_picks import DAYS, app  # noqa: F401  复用同一份小行情


def long_book(rows: list[list], etf: list[list] | None = None) -> bytes:
    """某券商的长表：个股页 + ETF 页。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "个股"
    ws.append(["证券代码", "证券名称", "产品结构", "执行价", "1M报价", "2M报价", "3M报价", "6M报价", "12M报价", "交易规模（万）"])
    for r in rows:
        ws.append(r)
    if etf is not None:
        e = wb.create_sheet("ETF")
        e.append(["证券代码", "产品结构", "执行价", "1M报价", "2M报价", "3M报价", "6M报价", "12M报价", "交易规模（万）"])
        for r in etf:
            e.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def wide_book(rows: list[list]) -> bytes:
    """国君飞书表导出的样子：前两行是风险提示和分组标题，第三行才是表头；还有一个雪球分页要跳过。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "香草报价"
    ws.append(["风险提示：本材料仅供参考"])
    ws.append([None, None, "个股平值期权"])
    ws.append(["证券代码", "证券简称", "100c1m", "100c3m", "105c1m", "80c1m"])
    for r in rows:
        ws.append(r)
    s = wb.create_sheet("个股雪球")
    s.append(["证券代码", "证券简称", "100c1m"])
    s.append(["600000.SH", "乙股份", "9.9%"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ---------------------------------------------------------------- 解析
def test_norm_code_and_date():
    assert norm_code("000001.SZ") == "sz000001" and norm_code("600000.sh") == "sh600000"
    assert norm_code("510050") == "sh510050" and norm_code("159915") == "sz159915" and norm_code("abc") is None
    assert date_from_name("GJRM_Call_Snowball_20261130.xlsx") == "2026-11-30"
    assert date_from_name("个股及ETF香草看涨 2026-11-27_副本.xlsx") == "2026-11-27" and date_from_name("x.xlsx") is None


def test_parse_long_book_dedups_etf_and_reads_cap():
    data = long_book(
        [["000001.SZ", "甲股份", "van", "100%", "2.60%", "3.76%", "4.50%", "6.95%", "10.65%", 500],
         ["000001.SZ", "甲股份", "van", "105%", "1.27%", "2.39%", "3.13%", "5.70%", "9.61%", 500],
         ["510050.SH", "0", "van", "100%", "3.07%", "4.41%", "5.27%", "7.78%", "11.81%", 500],   # 个股页里混进来的 ETF
         ["000002.SZ", "丁", "雪球", "100%", "9%", "", "", "", "", 500]],                          # 不是香草，跳过
        etf=[["510050.SH", "van", "100%", "3.07%", "4.41%", "5.27%", "7.78%", "11.81%", 500]])
    r = parse_workbook(data)
    rows = {(x["code"], x["strike"], x["tenor"]): x for x in r["rows"]}
    assert len(r["rows"]) == 15 and r["sheets"] == ["个股", "ETF"]
    assert rows[("sz000001", 100, 1)]["fee"] == pytest.approx(0.026) and rows[("sz000001", 105, 12)]["fee"] == pytest.approx(0.0961)
    assert rows[("sz000001", 100, 1)]["cap"] == 500 and rows[("sh510050", 100, 3)]["kind"] == "etf"
    assert rows[("sh510050", 100, 3)]["name"] is None and ("sz000002", 100, 1) not in rows


def test_parse_wide_book_skips_blank_and_snowball():
    data = wide_book([["600000.SH", "乙股份", 0.047, "7.6%", None, "20.6%"],
                      ["600006.SH", "东风", None, None, None, None]])                  # 整行留空 = 没报价
    r = parse_workbook(data)
    got = {(x["code"], x["strike"], x["tenor"]): x["fee"] for x in r["rows"]}
    assert got == {("sh600000", 100, 1): pytest.approx(0.047), ("sh600000", 100, 3): pytest.approx(0.076), ("sh600000", 80, 1): pytest.approx(0.206)}
    assert r["sheets"] == ["香草报价"] and r["listed"] == ["sh600000", "sh600006"]


def test_parse_rejects_unrelated_file():
    wb = openpyxl.Workbook()
    wb.active.append(["随便", "一张表"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(QuoteFileError):
        parse_workbook(buf.getvalue())
    with pytest.raises(QuoteFileError):
        parse_workbook(b"not an xlsx")


# ---------------------------------------------------------------- 计算
def test_implied_vol_round_trip():
    for vol, m, k in [(0.3, 1, 100), (0.45, 3, 100), (0.25, 12, 105), (0.6, 6, 80)]:
        assert A.implied_vol(A.bs_call(vol, m / 12, k / 100), m, k) == pytest.approx(vol, abs=1e-6)
    assert A.implied_vol(0.001, 1, 80) is None          # 低于内在价值


def test_realized_vol_uses_only_days_up_to_quote_date():
    rng = np.random.default_rng(0)
    r = rng.normal(0, 0.02, 80)
    dates = pd.bdate_range("2026-07-01", periods=81).strftime("%Y-%m-%d")
    closes = pd.DataFrame({"code": "sz000001", "date": dates, "close": 10 * np.exp(np.r_[0, r.cumsum()])})
    rv = A.realized_vols(closes, dates[60])
    assert rv.at["sz000001", 1] == pytest.approx(np.std(r[40:60], ddof=1) * np.sqrt(252))
    assert pd.isna(rv.at["sz000001", 6])                 # 不够 120 天


def _q(date, broker, code, fee, tenor=3, strike=100, kind="stock", name=None):
    return {"date": date, "broker": broker, "code": code, "name": name or code, "kind": kind, "strike": strike, "tenor": tenor, "fee": fee, "cap": None}


def test_detect_all_types():
    floor = [_q("d2", "甲", f"sz9{i:05d}", 0.03) for i in range(A.FLOOR_MIN)]     # 一堆票报同一个最低价 = 保底价
    today = pd.DataFrame(floor + [
        _q("d2", "甲", "sz000001", A.bs_call(0.20, 0.25)),            # 隐含 20%，实际 40% → 偏便宜
        _q("d2", "甲", "sh600000", A.bs_call(0.60, 0.25)),            # 隐含 60%，实际 30% → 偏贵
        _q("d2", "甲", "sh600519", 0.08), _q("d2", "乙", "sh600519", 0.12),     # 两家差 1.5 倍
        _q("d2", "甲", "sz000002", 0.10, tenor=1),                     # 比上次 0.07 涨了
        _q("d2", "甲", "sz000003", 0.06, tenor=1),                     # 新报
        *[_q("d2", "甲", f"sz8{i:05d}", A.bs_call(0.30, 0.25) + i * 1e-5) for i in range(5)],     # 几只正常的：隐含和实际差不多
    ])
    prev = pd.DataFrame([_q("d1", "甲", "sz000002", 0.07, tenor=1), _q("d1", "甲", "sz000004", 0.05, tenor=1)])   # 000004 停报
    today, prev = A.mark_floor(today), A.mark_floor(prev)
    assert today.floor.sum() == A.FLOOR_MIN
    rv = pd.DataFrame({3: {"sz000001": 0.40, "sh600000": 0.30, "sh600519": 0.30, "sz900000": 0.9, **{f"sz8{i:05d}": 0.30 for i in range(5)}}})
    got = {(a["code"], a["type"]) for a in A.detect(today, {"甲": prev}, rv)}
    assert {("sz000001", "cheap"), ("sh600000", "rich"), ("sh600519", "split"), ("sz000002", "jump_up"),
            ("sz000004", "dropped"), ("sz000003", "new")} <= got
    assert ("sz900000", "cheap") not in got                       # 保底价不算便宜


# ---------------------------------------------------------------- 接口
def test_api_admin_only_upload_mark_and_ask(app):  # noqa: F811
    c = TestClient(app)
    app.state.auth.register("用户", "13900000000", "user1234", "user1234", status="active")
    assert c.post("/api/auth/login", json={"account": "用户", "password": "user1234"}).status_code == 200
    # 普通用户：能看，不能上传、删除、改名、触发取数
    assert c.get("/api/quotes/card").json()["date"] is None and c.get("/api/quotes/ask/sz000001").json() == {"quotes": None}
    assert c.post("/api/quotes/upload", params={"broker": "x", "date": DAYS[2]}, content=b"x").status_code == 403
    assert [c.get(u).status_code for u in ("/api/quotes/uploads", "/api/quotes/jobs")] == [403, 403]
    assert [c.post(u, json=b).status_code for u, b in (("/api/quotes/jobs/feishu", {}), ("/api/quotes/remove", {"date": DAYS[2], "broker": "x"}),
                                                        ("/api/quotes/rename", {"old": "a", "new": "b"}))] == [403, 403, 403]
    c.cookies.clear()
    login_as_admin(c)
    assert c.get("/api/quotes/card").json()["date"] is None

    day1 = long_book([["000001.SZ", "甲股份", "van", "100%", "3.00%", "", "6.00%", "", "", 500],
                      ["600000.SH", "乙股份", "van", "100%", "4.00%", "", "7.00%", "", "", 500]])
    r = c.post("/api/quotes/upload", params={"broker": "甲证券", "filename": f"香草看涨 {DAYS[2]}.xlsx"}, content=day1)
    assert r.status_code == 200, r.text
    assert r.json() == {"date": DAYS[2], "broker": "甲证券", "count": 4, "codes": 2, "sheets": ["个股"], "unquoted": 0}
    day2 = long_book([["000001.SZ", "甲股份", "van", "100%", "4.00%", "", "6.00%", "", "", 500]])        # 甲涨价，乙停报
    assert c.post("/api/quotes/upload", params={"broker": "甲证券", "date": DAYS[3]}, content=day2).status_code == 200
    wide = wide_book([["000001.SZ", "甲股份", "3.1%", "9.6%", None, None]])                              # 另一家 3 个月报 9.6%（是 6% 的 1.6 倍）
    assert c.post("/api/quotes/upload", params={"broker": "国君", "filename": f"GJRM_{DAYS[3].replace('-', '')}.xlsx"}, content=wide).status_code == 200
    assert c.post("/api/quotes/upload", params={"broker": "甲证券"}, content=day2).status_code == 422          # 看不出日期

    d = c.get("/api/quotes").json()
    assert d["date"] == DAYS[3] and d["dates"] == [DAYS[3], DAYS[2]] and {b["broker"] for b in d["brokers"]} == {"甲证券", "国君"}
    types = {(a["code"], a["type"]) for a in d["anomalies"]}
    assert {("sz000001", "jump_up"), ("sh600000", "dropped"), ("sz000001", "split")} <= types
    assert d["params"]["cheap"] == A.REL_CHEAP and d["counts"]["dropped"] == 1

    card = c.get("/api/quotes/card").json()
    assert card["brokers"] == 2 and card["flagged"] == 1 and card["stars"][0]["name"] == "甲股份" and card["signals"] == {"high": 0, "watch": 0, "obs": 1}
    assert [(x["code"], x["level"], x["brokers"][0]["broker"]) for x in d["signals"]] == [("sz000001", "obs", "甲证券")]    # 1 个月 3% → 4%

    assert c.post("/api/quotes/marks", json={"date": DAYS[3], "code": "sz000001", "tag": "关注", "note": "分歧大"}).status_code == 200
    assert c.post("/api/quotes/marks", json={"date": DAYS[3], "code": "sz000001", "tag": "能做"}).status_code == 200      # 再标就是改
    assert c.post("/api/quotes/marks", json={"date": DAYS[3], "code": "sz000001", "tag": "乱写"}).status_code == 422
    marks = c.get("/api/quotes").json()["marks"]
    assert len(marks) == 1 and marks[0]["tag"] == "能做" and marks[0]["note"] is None

    s = c.get("/api/quotes/stock/sz000001").json()
    assert s["name"] == "甲股份" and len(s["quotes"]) == 4 and {h["date"] for h in s["history"]} == {DAYS[2], DAYS[3]}
    assert len(s["marks"]) == 1

    ask = c.get("/api/quotes/ask/SZ000001").json()["quotes"]
    assert ask["date"] == DAYS[3] and [(i["broker"], i["horizon"], i["fee"]) for i in ask["items"]] == [   # 按期限、再按价格从低到高
        ("国君", 21, 0.031), ("甲证券", 21, 0.04), ("甲证券", 63, 0.06), ("国君", 63, 0.096)]

    # 换成普通用户：看得到报价、异常和门槛，但没有行情日期、谁传的；标记只看到自己的
    admin_cookies = dict(c.cookies)
    c.cookies.clear()
    assert c.post("/api/auth/login", json={"account": "用户", "password": "user1234"}).status_code == 200
    u = c.get("/api/quotes").json()
    assert u["date"] == DAYS[3] and len(u["anomalies"]) == len(d["anomalies"]) and u["marks"] == [] and u["signals"] == d["signals"]
    assert not {"rv_asof", "data_end"} & set(u) and "uploaded_by" not in u["brokers"][0] and u["params"]["cheap"] == A.REL_CHEAP
    assert c.get("/api/quotes/stock/sz000001").json()["marks"] == [] and c.get("/api/quotes/ask/sz000001").json()["quotes"]["date"] == DAYS[3]
    assert c.post("/api/quotes/marks", json={"date": DAYS[3], "code": "sz000001", "tag": "不碰"}).status_code == 200
    assert [m["tag"] for m in c.get("/api/quotes").json()["marks"]] == ["不碰"] and c.get("/api/quotes/card").json()["marked"] == 1
    c.cookies.clear()
    c.cookies.update(admin_cookies)
    assert {m["tag"] for m in c.get("/api/quotes").json()["marks"]} == {"能做", "不碰"}          # 管理员看得到所有人的

    assert c.post("/api/quotes/marks/remove", json={"date": DAYS[3], "code": "sz000001"}).status_code == 200
    assert c.post("/api/quotes/remove", json={"date": DAYS[3], "broker": "国君"}).status_code == 200
    assert c.post("/api/quotes/remove", json={"date": DAYS[3], "broker": "国君"}).status_code == 404
    assert [b["broker"] for b in c.get("/api/quotes").json()["brokers"]] == ["甲证券"]


def test_parse_call_style_headers_and_skip_other_sheets():
    """中信中证资本的写法：表头在第二行，列名“1M（100call）”“2m( 80call )”；“1m（8080）”是上端分成，不认。其他结构的分页跳过。"""
    wb = openpyxl.Workbook()
    other = wb.active
    other.title = "自动敲入敲出结构"
    other.append(["证券代码", "证券简称", None, "自动敲入敲出结构"])
    other.append([None, None, "压力线", " 70/100 6M"])
    other.append(["000001.SZ", "甲股份", 0.1, 0.05])
    ws = wb.create_sheet("香草看涨报价")
    ws.append([None, None, "普通香草平值看涨", None, "实值看涨", "上端分成"])
    ws.append(["证券代码", "证券简称", "1M（100call）", "3M（100call）", "2m( 80call )", "1m（8080）"])
    ws.append(["000001.SZ", "甲股份", 0.0265, 0.0445, 0.2061, 0.1987])
    ws.append(["600000.SH", "乙股份", "-", "-", "-", "-"])                     # 不报价的写“-”
    buf = io.BytesIO()
    wb.save(buf)
    r = parse_workbook(buf.getvalue())
    assert r["sheets"] == ["香草看涨报价"] and r["listed"] == ["sh600000", "sz000001"]
    assert {(x["strike"], x["tenor"]): x["fee"] for x in r["rows"]} == {(100, 1): 0.0265, (100, 3): 0.0445, (80, 2): 0.2061}
