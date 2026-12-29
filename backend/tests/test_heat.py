"""个股人气：排名怎么补、落后一天怎么认、只有最热的一批才下结论；题材指数涨了多少。"""
from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from sixiang.analysis import heat, mood
from sixiang.data import extras
from sixiang.data.ifind import IFindError

DAYS = pd.bdate_range("2026-01-05", periods=6)


def _store(tmp_path, dates, n=600):
    rows = [pd.DataFrame({"date": d, "code": [f"sh6{(i + k) % n:05d}" for i in range(n)], "heat": np.arange(n, 0, -1.0), "rank": np.arange(1, n + 1)}) for k, d in enumerate(dates)]
    pd.concat(rows).to_parquet(tmp_path / "heat.parquet")
    snap = SimpleNamespace(path=tmp_path, calendar=DAYS)
    return SimpleNamespace(_current=lambda: (snap, None))


def test_rank_and_lesson(tmp_path):
    s = _store(tmp_path, DAYS[-2:])
    top = heat.stock(s, "sh600001")                                       # 前一天第 2，今天第 1
    assert (top["rank"], top["prev"], top["hot"], top["late"]) == (1, 2, True, False) and "不等于每一只都会跌" in heat.text(top)
    mid = heat.stock(s, "sh600200")
    assert mid["rank"] == 200 and mid["lesson"] is None and "最热" not in heat.text(mid)
    assert heat.stock(s, "sh600599") is None and heat.stock(s, "sz000001") is None      # 排太后面、没有的：不提
    b = heat.board(s, DAYS[-1], {"sh600001": "甲"}, {"sh600001": 0.05})
    assert len(b["stocks"]) == heat.TOP and b["stocks"][0] == {"code": "sh600001", "rank": 1, "prev": 2, "name": "甲", "pct": 0.05} and not b["late"]


def test_one_day_late_ok_older_hidden(tmp_path):
    s = _store(tmp_path, DAYS[-3:-1])
    assert heat.stock(s, "sh600001")["late"] is True
    assert heat.load(s, DAYS[-2])[1] is False                             # 回看那一天：不算晚
    assert heat.load(s, DAYS[0]) is None                                  # 不拿后来的人气冒充以前的
    assert heat.stock(_store(tmp_path, DAYS[:3]), "sh600001") is None      # 落后超过一天：不显示


class Fake:
    def __init__(self, empty=()):
        self.asked, self.empty = [], empty

    def call(self, endpoint, body):
        if endpoint == "cmd_history_quotation":
            codes = body["codes"].split(",")
            assert codes[0] == "000300.SH"
            return {"tables": [{"thscode": c, "time": ["2026-01-08", "2026-01-09"], "table": {"close": [100.0, 110.0]}} for c in codes]}
        if "idx_concept_daily" in body["formula"]:
            return {"tables": [{"table": {"ths_code": ["885001.TI"], "short_name": ["减速器"]}}]}
        day = body["formula"].split("trade_date=")[1][:8]
        self.asked.append(day)
        if day in self.empty:
            raise IFindError("data_pool 返回错误 -4001：no data.")
        return {"tables": [{"table": {"ths_code": ["600000.SH", "000001.SZ", "830001.BJ"], "heat_total": ["1.5", "9.5", "99"]}}]}


def test_fetch_only_missing_days(tmp_path):
    pd.DataFrame({"date": DAYS}).to_parquet(tmp_path / "calendar.parquet")
    end = DAYS[-1].strftime("%Y-%m-%d")
    late = Fake(empty={DAYS[-1].strftime("%Y%m%d")})
    a = extras.fetch_heat(late, tmp_path, end)                             # 当晚还没出：先存前两天的
    assert len(late.asked) == 3 and sorted(a.date.unique()) == list(DAYS[-3:-1])
    assert a[a.date == DAYS[-2]].set_index("code")["rank"].to_dict() == {"sz000001": 1, "sh600000": 2}      # 北交所不参与排名
    a.to_parquet(tmp_path / "heat.parquet")
    again = Fake()
    b = extras.fetch_heat(again, tmp_path, end)                            # 第二次只补缺的那天
    assert again.asked == [DAYS[-1].strftime("%Y%m%d")] and b.date.nunique() == 3

    class Broken:
        def call(self, *_):
            raise IFindError("网络错误")

    with pytest.raises(IFindError):
        extras.fetch_heat(Broken(), None, end)                             # 真出错不当成“没有数据”
    c = extras.fetch_concepts(Fake(), end)
    assert set(c.name) == {"减速器"} and len(c) == 2


def test_theme_run():
    con = pd.DataFrame({"减速器": np.linspace(100, 120, 25), "新概念": [np.nan] * 20 + [100, 101, 102, 103, 104]}, index=pd.bdate_range("2026-01-05", periods=25))
    day = con.index[-1]
    r = mood.ran(con, "减速器", day)
    assert r["pct20"] == pytest.approx(con["减速器"].iloc[-1] / con["减速器"].iloc[-21] - 1) and r["pct"] > 0
    assert mood.ran(con, "新概念", day)["pct20"] is None and mood.ran(con, "没有的", day) == mood.ran(None, "减速器", day) == {"pct": None, "pct20": None}
    assert mood.ran(con, "减速器", day + pd.Timedelta(days=5))["pct"] is None       # 指数没跟上这一天：不显示
