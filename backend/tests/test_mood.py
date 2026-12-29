"""今天的情绪：涨停、炸板、连板怎么认；状态怎么分；题材怎么挑；附属数据的时点。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sixiang.analysis import mood


def frame(rows):
    df = pd.DataFrame(rows, columns=["code", "date", "high", "close", "prev_close", "name"])
    df["date"] = pd.to_datetime(df["date"])
    return df.assign(amount=1e8, first_date=pd.Timestamp("2010-01-01"), sector="银行")


def test_flags_and_streak():
    d = mood.prepare(frame([
        ("sh600001", "2026-01-05", 11.0, 11.0, 10.0, "甲"),     # 涨停
        ("sh600001", "2026-01-06", 12.1, 12.1, 11.0, "甲"),     # 二连板
        ("sh600001", "2026-01-07", 13.31, 12.5, 12.1, "甲"),    # 摸到涨停价没封住：炸板
        ("sz300001", "2026-01-05", 11.5, 11.0, 10.0, "乙"),     # 创业板涨 10%：不是涨停
        ("sz300001", "2026-01-06", 13.2, 13.2, 11.0, "乙"),     # 创业板 20% 涨停
        ("sh600002", "2026-01-06", 10.0, 9.0, 10.0, "丙"),      # 跌停
        ("sh600003", "2026-01-06", 11.0, 11.0, 10.0, "*ST丁"),  # ST：不算
        ("bj830001", "2026-01-06", 13.0, 13.0, 10.0, "戊"),     # 北交所：不算
    ]))
    a = d[d.code == "sh600001"]
    assert list(a.zt) == [True, True, False] and list(a.streak) == [1, 2, 0] and list(a.touch) == [True, True, True] and list(a.yz) == [False, True, True]
    assert list(d[d.code == "sz300001"].zt) == [False, True] and bool(d[d.code == "sh600002"].fall.iloc[0])
    assert "bj830001" not in set(d.code) and not d[d.code == "sh600003"].ok.any()
    m = mood.metrics(d)
    day = m.loc["2026-01-06"]
    assert (day.zt, day.fall, day.height, day.chain) == (2, 1, 2, 1) and day.promo == 1.0          # 昨天涨停的 1 只，今天又涨停
    last = m.loc["2026-01-07"]
    assert last.zt == 0 and last.touch == 1 and last.bomb == 1.0 and last.relay == pytest.approx(12.5 / 12.1 - 1)
    assert m.state.isna().all()                                                                   # 历史太短，不硬给状态


def test_state_words():
    cases = [(80, 20), (80, 80), (20, 70), (10, 95), (20, 20), (50, 50), (float("nan"), 5)]
    assert [mood.state(e, lo) for e, lo in cases] == ["hot", "split", "ebb", "ice", "quiet", "normal", None]
    assert set(mood.STATES) == {"hot", "split", "ebb", "ice", "quiet", "normal"}


def test_themes_pick_concentrated_and_merge():
    rng = np.random.default_rng(1)
    codes = [f"sh6{i:05d}" for i in range(1000)]
    zt = np.zeros(1000, bool); zt[:12] = True; zt[500:504] = True                 # 前 12 只是同一个题材，另有 4 只零散的
    last = pd.DataFrame({"code": codes, "name": codes, "r": np.where(zt, 0.1, rng.normal(0, .01, 1000)), "zt": zt, "fall": False,
                         "streak": zt.astype(int), "sector": "机械"})
    tags = []
    for i in range(1000):
        t = ["融资融券", "机器人概念"] if i < 400 else ["融资融券"]                 # 机器人概念 400 只：大而全
        if i < 40:
            t += ["减速器", "2026中报预增"]                                          # 真正扎堆的题材
        if i < 30:
            t.append("丝杠")                                                        # 和减速器几乎是同一批票
        if 500 <= i < 520:
            t.append("跨境电商")
        tags.append(",".join(t))
    boards = pd.DataFrame({"code": codes, "sw2": ["通用设备"] * 500 + ["贸易"] * 500, "concepts": tags})
    recent = pd.DataFrame({"code": codes, "date": pd.Timestamp("2026-01-06"), "zt": zt})
    th = mood.themes(last, recent, boards, pd.Series({pd.Timestamp("2026-01-06"): zt.mean()}))
    names = [c["name"] for c in th["concepts"]]
    assert names[0] == "丝杠" and th["concepts"][0]["also"] == ["减速器"] and th["concepts"][0]["zt"] == 12     # 同一批票并成一条，更集中的那个当名字
    assert "机器人概念" not in names and "融资融券" not in names and "2026中报预增" not in names and "跨境电商" in names
    assert (th["industries"][0]["name"], th["industries"][0]["zt"], th["industries"][0]["n"]) == ("通用设备", 12, 500)
    assert not mood.is_theme("沪股通") and not mood.is_theme("同花顺漂亮100") and mood.is_theme("固态电池")
    fallback = mood.themes(last, recent, None)                                     # 没有板块归属：退回日线里的行业
    assert fallback["level"] == "申万一级" and fallback["concepts"] == [] and fallback["industries"][0]["name"] == "机械"


def test_overnight_numbers_only_use_earlier_dates():
    day = pd.Timestamp("2026-01-06")
    days = pd.DataFrame({"amount": [1e9] * 30, "zt": 1, "n": 10}, index=pd.bdate_range(end=day, periods=30))
    cross = pd.DataFrame({"date": pd.to_datetime(["2026-01-02", "2026-01-05", "2026-01-06"]), "VIX": [20.0, 22.0, 99.0], "MARGIN": [np.nan] * 3})
    m = mood.Mood("t", days, pd.DataFrame(), pd.DataFrame(), None, cross, {})
    a = mood.angles(m)
    assert a["vix"]["value"] == 22.0 and a["vix"]["chg"] == pytest.approx(0.1)     # 当天那行（美国时间还没收盘）不能用
    assert "margin" not in a and "basis" not in a and a["volume"]["vs20"] == pytest.approx(0)
    assert [x["key"] for x in mood.angle_lines(a)] == ["volume", "vix"]


def test_sql_flags_match_python_rule(tmp_path):
    """全市场走 SQL 打标记（省内存），小表走 prepare()：两处是同一套认法，这里拿真的行情库对一遍。"""
    from sixiang.data.baseline_import import import_baseline
    from sixiang.data.store import MarketStore

    from .conftest import write_daily

    src = tmp_path / "src"
    (src / "daily").mkdir(parents=True)
    dates = [d.strftime("%Y-%m-%d") for d in pd.bdate_range("2026-01-05", periods=80)]
    rng = np.random.default_rng(9)
    for code, name, step in (("sh600000", "甲", .10), ("sz300001", "乙", .20), ("sh688001", "丙", .20), ("sh600002", "*ST丁", .05), ("sz000001", "戊", .10), ("sh600519", "己", .10)):
        rows, prev = [], 10.0
        for i, day in enumerate(dates):
            kind = rng.choice(["up", "down", "bomb", "flat", "flat", "flat"]) if i > 0 else "flat"
            lim = round(prev * (1 + step) + 1e-9, 2); low = round(prev * (1 - step) + 1e-9, 2)
            close = {"up": lim, "down": low, "bomb": round(prev * (1 + step / 2), 2), "flat": round(prev * (1 + rng.normal(0, .01)), 2)}[kind]
            high = lim if kind in ("up", "bomb") else max(close, prev)
            rows.append((day, prev, high, min(close, prev), close, prev)); prev = close
        write_daily(src / "daily" / f"{code}.csv", code, name, rows)
    import_baseline(src, tmp_path / "data" / "market", "v-test", workers=1, log=lambda *_: None)
    store = MarketStore(tmp_path / "data" / "market")
    snap, cur = store._current()
    sql = cur.execute(mood.FLAG_SQL, [pd.Timestamp("2026-01-01").date()]).df()
    raw = cur.execute("""SELECT d.code, d.date, d.high, d.close, d.prev_close, d.amount, d.name, s.first_date, s.sector_l1 AS sector
                         FROM daily d JOIN securities s ON s.code = d.code WHERE d.prev_close > 0 AND d.volume > 0""").df()
    raw["date"] = pd.to_datetime(raw["date"]); raw["first_date"] = pd.to_datetime(raw["first_date"])
    py = mood.prepare(raw)
    assert len(sql) == len(py) == 480 and py.zt.sum() > 20 and py.fall.sum() > 20 and (py.touch & ~py.zt).sum() > 20 and py.ok.sum() > 0
    for col in ("zt", "touch", "fall", "ok"):
        assert list(sql[col].astype(bool)) == list(py[col].astype(bool)), col
    assert np.allclose(sql.r, py.r, atol=1e-6)
    a = mood.metrics(mood.chain(sql.assign(date=pd.to_datetime(sql["date"]))), py.groupby("date").amount.sum())
    b = mood.metrics(py)
    assert a[["zt", "fall", "touch", "height", "chain", "n", "up"]].equals(b[["zt", "fall", "touch", "height", "chain", "n", "up"]])
    got = mood.load(store).days
    assert list(got.index) == list(b.index) and (got[["zt", "fall", "height"]].to_numpy() == b[["zt", "fall", "height"]].to_numpy()).all()


def test_cross_fetch_keeps_each_calendar():
    """跨资产日线一个品种一次请求：美股休市或没收盘的那天，A 股期货的数不能跟着丢。"""
    from sixiang.data import extras

    class Fake:
        def __init__(self):
            self.asked = []

        def call(self, endpoint, body):
            if endpoint == "date_sequence":
                return {"tables": [{"time": ["2026-11-30"], "table": {"ths_dividend_rate_index": [3.05]}}]}
            if endpoint == "edb_service":
                return {"tables": [{"id": ["S004273887"], "time": ["2026-11-30", "2026-11-27"], "value": ["21640.9", "21071.1"]}]}
            self.asked.append(body["codes"])
            if body["codes"] == "SPX.GI":
                return {"tables": [{"thscode": "SPX.GI", "time": ["2026-11-27", "2026-11-30"], "table": {"close": [7297.49, 7344.73]}}]}
            if body["codes"] == "IFZL.CFE":
                return {"tables": [{"thscode": "IFZL.CFE", "time": ["2026-11-26", "2026-11-27", "2026-11-30", "2026-12-01"], "table": {"close": [4070.0, 4075.0, 4082.6, 4062.8]}}]}
            if body["codes"] == "VIX.GI":
                raise RuntimeError("这一个取不到")
            return {"tables": []}

    fake = Fake()
    out = extras.fetch_cross(fake, "2026-11-26", "2026-12-01").set_index("date")
    assert all("," not in c for c in fake.asked) and len(fake.asked) == len(extras.QUOTES)
    assert out.IF["2026-11-26"] == 4070.0 and out.IF["2026-12-01"] == 4062.8          # 美股没有的两天，期货照样在
    assert np.isnan(out.SPX["2026-12-01"]) and "VIX" not in out and out.MARGIN["2026-11-30"] == 21640.9 and out.DY300["2026-11-30"] == 3.05


def test_look_back_by_date(tmp_path):
    """回看：最近 30 个交易日里的任意一天都能出一份完整复盘；更早的、没有行情的日子拒绝。"""
    from sixiang.data.baseline_import import import_baseline
    from sixiang.data.store import MarketStore

    from .conftest import write_daily

    src = tmp_path / "src"
    (src / "daily").mkdir(parents=True)
    dates = pd.bdate_range("2025-09-01", periods=320)
    rng = np.random.default_rng(12)
    for code, name in (("sh600000", "甲"), ("sz000001", "乙"), ("sh600519", "丙"), ("sh600001", "丁")):
        rows, prev = [], 10.0
        for day in dates:
            up = rng.random() < .15
            close = round(prev * 1.1 + 1e-9, 2) if up else round(prev * (1 + rng.normal(0, .01)), 2)
            rows.append((day.strftime("%Y-%m-%d"), prev, max(close, prev), min(close, prev), close, prev)); prev = close
        write_daily(src / "daily" / f"{code}.csv", code, name, rows)
    import_baseline(src, tmp_path / "data" / "market", "v-look", workers=1, log=lambda *_: None)
    store = MarketStore(tmp_path / "data" / "market")
    now = mood.today(store)
    assert now["is_latest"] and now["date"] == now["latest"] == dates[-1].strftime("%Y-%m-%d") and now["summary"].startswith("今天") and len(now["strip"]) == 30
    past_day = now["strip"][10]
    past = mood.today(store, past_day["date"])
    assert not past["is_latest"] and past["date"] == past_day["date"] and past["latest"] == now["latest"] and past["summary"].startswith("当天")
    assert past["facts"]["zt"] == past_day["zt"] and past["strip"] == now["strip"]                    # 数字和状态条上那一格对得上；状态条始终是最近 30 天
    d = mood.load(store).detail
    want = d[(d.date == past_day["date"]) & (d.streak >= 2)]
    assert sum(past["ladder"]["levels"].values()) == len(want) and {s["name"] for s in past["ladder"]["stocks"]} <= {"甲", "乙", "丙", "丁"}
    for bad in (dates[-40].strftime("%Y-%m-%d"), "2026-11-22", "2030-01-01"):
        with pytest.raises(mood.NoSuchDay):
            mood.today(store, bad)


def test_grades_cover_every_word_and_gist():
    """每句结论都要有冷热档（风格除外）；归纳的那句话和下面几格对得上。"""
    words = set()
    for x in np.linspace(-1, 1, 81):
        a = {"volume": {"amount": 1e12, "vs20": x}, "margin": {"balance": 1.0, "chg5": x / 10}, "basis": {"value": x / 50, "pos": (x + 1) / 2}, "vix": {"value": 25 + 15 * x, "chg": 0, "pos": .5}}
        p = (x + 1) / 2
        mo = {"liquidity": {"dr007": 1.5, "pos": p}, "equity": {"dy": 3, "bond": 2, "gap": 1, "pos": p}, "credit": {"spread": .4, "pos": p}, "term": {"spread": .5, "pos": p}}
        words |= {i["say"] for i in mood.angle_lines(a) + mood.money_lines(mo)[1]}
    assert words == set(mood.GRADE)
    line = lambda **k: [{"key": a, "say": b} for a, b in k.items()]      # noqa: E731
    g = mood.gist(line(volume="明显缩量", margin="杠杆资金在撤", basis="对冲的人比平时急", style="今天大票更强"), line(liquidity="银行间的钱很松", equity="拿股票比拿国债划算得多"))
    assert g == {"now": "参与的钱在变少，怕跌的人比平时多", "slow": "大环境的钱很松，拿股票比拿国债划算"}
    assert mood.gist(line(volume="放量", margin="杠杆资金在撤"), [])["now"] == "成交和杠杆资金方向不一" and mood.gist([], []) == {"now": None, "slow": None}
    assert mood.graded(line(style="今天大票更强"))[0]["grade"] is None


def test_money_and_snapshots(tmp_path):
    """钱多不多：只用当天及以前的数，位置按历史算；快照：存下最新那天，之后回看读原样，“今天”改成“当天”。"""
    days = pd.bdate_range("2014-01-01", "2026-01-30")
    rng = np.random.default_rng(3)
    cross = pd.DataFrame({"date": days, "DY300": 2 + rng.normal(0, .1, len(days)), "CN10Y": np.linspace(4, 1.6, len(days)),
                          "CN1Y": np.linspace(3, 1.2, len(days)), "AAA1Y": np.linspace(3.8, 1.5, len(days)), "DR007": np.r_[np.full(len(days) - 1, 2.0), 9.9]})
    m = mood.Mood("t", pd.DataFrame({"zt": 1}, index=days), pd.DataFrame(), pd.DataFrame(columns=["code", "name", "sector"]), None, cross, {})
    mo = mood.money(m, days[-2])
    assert mo["liquidity"]["dr007"] == pytest.approx(2.0)                       # 最后一天的 9.9 还没发生
    assert mo["equity"]["gap"] == pytest.approx(cross.DY300.iloc[-2] - cross.CN10Y.iloc[-2]) and mo["equity"]["pos"] > 0.9
    assert mo["term"]["spread"] == pytest.approx(cross.CN10Y.iloc[-2] - cross.CN1Y.iloc[-2]) and mo["term"]["pos"] < 0.1
    word, lines = mood.money_lines(mo)
    assert [x["key"] for x in lines] == ["liquidity", "equity", "credit", "term"] and "划算" in lines[1]["say"] and "的日子低" in lines[3]["detail"]
    assert mood.money(mood.Mood("t", m.days, m.detail, m.info, None, None, {})) == {}

    class S:
        market_dir = tmp_path / "market"
    store = S()
    assert mood.saved_dates(store) == [] and mood.saved(store, "2026-01-29") is None
    mood.save(store, {"date": "2026-01-29", "summary": "今天亢奋：…", "angles": [{"say": "今天小票更强", "detail": "x"}], "strip": [1], "latest": "x"})
    got = mood.saved(store, "2026-01-29")
    assert mood.saved_dates(store) == ["2026-01-29"] and "strip" not in got and "latest" not in got and got["summary"] == "今天亢奋：…"
