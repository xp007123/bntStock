"""报价的数据来源：飞书表格解码与取数、ETF 日线同步与复权、问期权问 ETF。全部不联网（飞书用假的 HTTP，iFinD 用假客户端）。"""
from __future__ import annotations

import base64
import datetime as dt
import gzip
import json
import struct

import httpx
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from sixiang.quotes import feishu
from sixiang.quotes.etf import EtfStore
from sixiang.quotes.service import FEISHU_SOURCES

from .conftest import login_as_admin
from .test_picks import app  # noqa: F401  复用同一份小行情


# ---------------------------------------------------------------- 手工拼飞书的 protobuf
def _v(n: int) -> bytes:
    out = b""
    while True:
        b, n = n & 0x7F, n >> 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


def _f(field: int, value) -> bytes:
    if isinstance(value, int):
        return _v(field << 3) + _v(value)
    if isinstance(value, str):
        value = value.encode()
    return _v(field << 3 | 2) + _v(len(value)) + value


def make_block(rows: list[list], sheet_id: str = "184feb") -> str:
    """把一张表编码成飞书数据块（gzip + base64），格式同 feishu.decode_block 读的那样。"""
    nums, texts, desc, idx = [], [], [b""], []
    for line in rows:
        for v in line:
            if v is None:
                idx.append(0)
                continue
            if isinstance(v, float):
                nums.append(v)
                desc.append(_f(1, 2) + _f(2, len(nums) - 1) + _f(6, 0))
            else:
                texts.append(v)
                desc.append(_f(1, 3) + _f(2, len(texts) - 1) + _f(6, 0))
            idx.append(len(desc) - 1)
    rng = _f(3, len(rows)) + _f(4, len(rows[0])) + _f(5, sheet_id)
    pool = _f(1, struct.pack(f"<{len(nums)}d", *nums)) + b"".join(_f(2, t) for t in texts)
    grid = _f(1, b"".join(_v(i) for i in idx)) + b"".join(_f(2, d) for d in desc)
    cells = _f(1, rng) + _f(2, pool) + _f(6, grid)
    raw = _f(1, _f(1, 3) + _f(2, _f(1, 12) + _f(12, cells)))
    return base64.b64encode(gzip.compress(raw)).decode()


def _z(b: bytes) -> str:
    return base64.b64encode(gzip.compress(b)).decode()


SHEET = [["风险提示", None, None, None],
         [None, None, "个股平值期权", None],
         ["证券代码", "证券简称", "100c1m", "100c3m"],
         ["600000.SH", "乙股份", 0.0469, 0.0755],
         ["000001.SZ", "甲股份", None, None]]


def fake_feishu(rows=SHEET, title="GJRM_Call_Snowball_20261119", revision=7, split=False):
    """假的飞书：文档页、get_node、client_vars；split=True 时“香草报价”的块不在快照里，要另外 GET block。"""
    top = _f(1, _f(1, "184feb") + _f(3, "香草报价") + _f(9, "#133c9a")) + _f(1, _f(1, "NTG0JK") + _f(3, "指数香草"))
    meta = {"184feb": {"cellBlockMetas": [{"blockId": "blk1"}]}, "NTG0JK": {"cellBlockMetas": []}}
    block = make_block(rows)

    def handler(req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.startswith("/wiki/"):
            return httpx.Response(200, text="<html></html>", headers={"set-cookie": "_csrf_token=abc; Path=/"})
        if path.endswith("/tree/get_node/"):
            return httpx.Response(200, json={"code": 0, "data": {"obj_token": "TOK", "title": title}})
        if path.endswith("/sheet/client_vars"):
            body = json.loads(req.content)
            assert body["token"] == "TOK" and body["schemaVersion"] == 9
            snap = {"gzipTopSnapshot": _z(top), "gzipBlockMeta": _z(json.dumps(meta).encode()), "blocks": {} if split else {"blk1": block}}
            return httpx.Response(200, json={"code": 0, "data": {"revision": revision, "snapshot": snap}})
        if path.endswith("/sheet/block"):
            assert req.url.params["blockIds"] == "blk1"
            return httpx.Response(200, json={"code": 0, "data": {"blocks": {"blk1": block}}})
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(handler), base_url="https://x.feishu.cn")


@pytest.mark.parametrize("split", [False, True])
def test_fetch_sheet_decodes_cells(split):
    s = feishu.fetch_sheet("https://x.feishu.cn/wiki/ABC123", "香草报价", client=fake_feishu(split=split))
    assert s.title == "GJRM_Call_Snowball_20261119" and s.revision == 7
    assert s.rows[2] == ("证券代码", "证券简称", "100c1m", "100c3m")
    assert s.rows[3] == ("600000.SH", "乙股份", 0.0469, 0.0755) and s.rows[4] == ("000001.SZ", "甲股份", None, None)
    with pytest.raises(feishu.FeishuError, match="没有“个股雪球”"):
        feishu.fetch_sheet("https://x.feishu.cn/wiki/ABC123", "个股雪球", client=fake_feishu())


def test_decode_rejects_mismatched_cells():
    raw = gzip.decompress(base64.b64decode(make_block([["a", "b"], ["c", "d"]])))
    broken = raw.replace(_f(3, 2) + _f(4, 2), _f(3, 3) + _f(4, 2))       # 说 3 行，实际只有 2 行的格子
    with pytest.raises(feishu.FeishuError, match="格子数对不上"):
        feishu.decode_block(broken)


def test_fetch_feishu_saves_skips_and_guards(app, monkeypatch):  # noqa: F811
    svc = app.state.quotes
    calls = {"rows": SHEET, "rev": 7, "title": "GJRM_Call_Snowball_20261118"}

    def fake_fetch(url, sheet, client=None):
        return feishu.fetch_sheet(url, sheet, client=fake_feishu(calls["rows"], calls["title"], calls["rev"]))
    monkeypatch.setattr("sixiang.quotes.service.fetch_sheet", fake_fetch)

    r = svc.fetch_feishu()
    assert r["ok"] and r["date"] == "2026-11-18" and r["count"] == 2 and not r["skipped"]
    assert svc.fetch_feishu()["skipped"]                                    # 版本号没变，不重复入库
    calls["rev"] = 8
    assert not svc.fetch_feishu()["skipped"]                                # 表改过，重取
    day = svc.store.days()[0]
    assert day["source"] == "feishu" and day["broker"] == FEISHU_SOURCES[0]["broker"] and "版本 8" in day["filename"]

    # 第二天只读到很少的报价：当作读错了，不入库
    calls.update(title="GJRM_Call_Snowball_20261119", rev=9, rows=SHEET[:3] + [["600519.SH", "丙", 0.05, None]])
    r = svc.fetch_feishu()
    assert not r["ok"] and "可能读错了" in r["message"] and [d["date"] for d in svc.store.days()] == ["2026-11-18"]
    calls.update(title="没有日期的标题", rev=10)
    assert "看不出报价日期" in svc.fetch_feishu()["message"]
    assert svc.job_status()["feishu"][0]["ok"] is False


# ---------------------------------------------------------------- ETF 日线
class FakeIFinD:
    """按天给出 ETF 的不复权日线。第 dividend 天分红：前收盘价比前一天收盘低 0.1。"""

    def __init__(self, days: list[dt.date], dividend: int | None = None):
        self.days, self.dividend, self.requests = days, dividend, []

    def history(self, codes, start, end, indicators, adjusted=False):
        self.requests.append((tuple(codes), start, end))
        out = {}
        for c in codes:
            if c == "sh599999":                       # iFinD 没这只
                continue
            closes = 1 + 0.01 * np.arange(len(self.days))
            prev = np.r_[closes[0], closes[:-1]]
            if self.dividend is not None:
                prev[self.dividend] -= 0.1
            df = pd.DataFrame({"date": self.days, "open": closes, "high": closes, "low": closes, "close": closes, "preClose": prev,
                               "volume": 100.0, "amount": 1000.0})
            out[c] = df[(df.date >= dt.date.fromisoformat(start)) & (df.date <= dt.date.fromisoformat(end))].reset_index(drop=True)
        return out

    def call(self, endpoint, body):
        assert endpoint == "basic_data_service"
        return {"tables": [{"thscode": c, "table": {"ths_fund_short_name_fund": [f"ETF{c[:6]}"]}} for c in body["codes"].split(",")]}


def test_etf_sync_full_then_incremental_with_dividend(tmp_path):
    days = list(pd.bdate_range("2026-06-01", periods=30).date)
    store = EtfStore(tmp_path / "etf")
    first = FakeIFinD(days[:20], dividend=10)
    r = store.sync(first, ["sh510050", "sh599999"], days[19], log=lambda *_: None)
    assert r == {"new": 1, "updated": 0, "rows_added": 20, "missing": ["sh599999"]}
    assert first.requests[0][1] == "2000-01-01"                                   # 第一次补全上市以来
    df = store.frame()
    assert len(df) == 20 and df.name.iloc[0] == "ETF510050"
    adj = (df.close * df.adj_factor).to_numpy()
    # 分红那天：不复权收盘看起来只涨了 0.01，复权后应当是 (收盘 / 前收盘) 的涨幅
    assert adj[10] / adj[9] == pytest.approx(df.close[10] / df.prev_close[10])

    second = FakeIFinD(days, dividend=10)
    r = store.sync(second, ["sh510050"], days[-1], log=lambda *_: None)
    assert r["updated"] == 1 and r["rows_added"] == 10 and second.requests[0][1] == days[19].isoformat()   # 只补新的
    df = store.frame()
    adj = (df.close * df.adj_factor).to_numpy()
    assert len(df) == 30 and adj[20] / adj[19] == pytest.approx(df.close[20] / df.close[19])               # 接缝处连续
    c = store.closes(["sh510050"], days[25].isoformat())
    assert list(c.date) == [d.isoformat() for d in days[25:]]


def test_ask_option_and_series_for_etf(app, tmp_path):  # noqa: F811
    days = list(pd.bdate_range("2025-01-01", periods=400).date)
    etf = app.state.quotes.etf
    client = FakeIFinD(days)
    etf.sync(client, ["sh510050"], days[-1], log=lambda *_: None)
    c = TestClient(app)
    login_as_admin(c)
    r = c.get("/api/ask/option", params={"code": "sh510050", "horizon": 21, "fee": 0.03})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "ETF510050" and r.json()["kind"] == "option"
    s = c.get("/api/ask/series", params={"code": "sh510050"}).json()
    assert len(s["close"]) == 400
    assert c.get("/api/ask/option", params={"code": "sh510300", "horizon": 21, "fee": 0.03}).status_code == 404   # 没有的 ETF


def test_notices_cached_and_etf_skipped(app):  # noqa: F811
    svc = app.state.quotes
    seen = []

    class C:
        def call(self, endpoint, body):
            seen.append(body)
            assert endpoint == "report_query" and body["codes"] == "601566.SH" and body["beginrDate"] == "2026-10-28"
            return {"tables": [{"table": {"reportDate": ["2026-11-11", "2026-11-18"], "reportTitle": ["业绩说明会", "股票交易异常波动的公告"],
                                          "pdfURL": ["u1", "u2"]}}]}
    svc._ifind = lambda: C()
    r = svc.notices("sh601566", "2026-11-27")
    assert [x["title"] for x in r["items"]] == ["股票交易异常波动的公告", "业绩说明会"]          # 新的在前
    svc.notices("sh601566", "2026-11-27")
    assert len(seen) == 1                                                                      # 取过的记住
    assert svc.notices("sh510050", "2026-11-27")["items"] == []                                # ETF 没有公告
