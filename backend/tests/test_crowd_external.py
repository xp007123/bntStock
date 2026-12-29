"""行业挤不挤；吃哪碗饭里的外部变量（黄金、铜、原油）只在关系够强且两年同向时才出现。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sixiang.analysis import crowd, exposure as ex


def test_crowd_position_and_words():
    dates = pd.bdate_range("2023-01-02", periods=800)
    rng = np.random.default_rng(2)
    amt = pd.DataFrame({"平稳": 100 + rng.normal(0, 1, 800), "变热": np.r_[np.full(780, 20.0), np.full(20, 80.0)],
                        "变冷": np.r_[np.full(780, 50.0), np.full(20, 5.0)]}, index=dates)
    t = crowd.table(amt)
    assert t.level["变热"] == "hot" and t.pos["变热"] > 0.97 and t.level["变冷"] == "cold" and abs(t.share.sum() - 1) < 1e-9
    assert crowd.level(0.9) == "warm" and crowd.level(0.5) == "normal" and crowd.level(None) is None
    hot = {"sector": "变热", "share": float(t.share["变热"]), "pos": float(t.pos["变热"]), "level": "hot"}
    assert "很挤" in crowd.text(hot) and "不等于马上要跌" in crowd.text(hot)
    assert "不等于" not in crowd.text({**hot, "level": "warm"})                       # 只有“很挤”才讲历史上之后怎么样
    short = crowd.table(amt.tail(300))                                              # 历史不够三年的一大半：不给位置
    assert short.pos.isna().all() and short.level.isna().all()


def test_external_needs_strength_in_both_years():
    rng = np.random.default_rng(4)
    dates = pd.bdate_range("2024-01-01", periods=500)
    market = rng.normal(0, .012, 500)
    gold = rng.normal(0, .01, 500); oil = rng.normal(0, .02, 500)
    rows = []

    def add(code, r):
        rows.extend((code, d, x, 1e10, "有色", code) for d, x in zip(dates, r))

    for i in range(30):
        add(f"p{i:02d}", market + rng.normal(0, .01, 500))
    add("gold", market + 1.2 * gold + rng.normal(0, .008, 500))                      # 两年都跟黄金
    add("airline", market - 0.5 * oil + rng.normal(0, .008, 500))                    # 两年都和原油反着
    add("fluke", market + np.r_[np.zeros(250), 1.5 * gold[250:]] + rng.normal(0, .008, 500))   # 只有近一年像：不算
    prices = pd.DataFrame({"AU": 400 * np.cumprod(1 + gold), "SC": 500 * np.cumprod(1 + oil)}, index=dates)
    f = ex.build(pd.DataFrame(rows, columns=["code", "date", "r", "w", "sector", "name"]), "t", prices)
    assert len(f.returns) == 500 and len(f.recent) == ex.WINDOW
    g, a = ex.external(f, "gold"), ex.external(f, "airline")
    assert g["name"] == "黄金" and g["corr"] > 0.3 and g["before"] > 0.2
    assert a["name"] == "原油" and a["corr"] < -0.3
    assert ex.external(f, "fluke") is None and ex.external(f, "p00") is None
    d = ex.decompose(f, "gold")
    assert d["days"] == ex.WINDOW and d["external"]["key"] == "AU" and "跟着黄金走" in ex.summary(d)
    assert "和原油反着走" in ex.summary(ex.decompose(f, "airline"))
    no_cross = ex.build(pd.DataFrame(rows, columns=["code", "date", "r", "w", "sector", "name"]), "t")
    assert ex.external(no_cross, "gold") is None                                      # 没有跨资产数据：这一行不出现


def test_linked_goods_only_for_related_stocks(monkeypatch):
    """煤、白银这些只看业务上有联系的票：走势一样像，没有联系的也不说。"""
    rng = np.random.default_rng(6)
    dates = pd.bdate_range("2024-01-01", periods=500)
    market, coal = rng.normal(0, .012, 500), rng.normal(0, .015, 500)
    rows = []
    for i in range(30):
        rows.extend((f"p{i:02d}", d, x, 1e10, "其他", f"p{i:02d}") for d, x in zip(dates, market + rng.normal(0, .01, 500)))
    for code in ("mine1", "mine2", "stranger"):
        rows.extend((code, d, x, 1e10, "煤炭", code) for d, x in zip(dates, market + coal + rng.normal(0, .008, 500)))
    price = pd.DataFrame({"JM": 1000 * np.cumprod(1 + coal)}, index=dates)
    frame = pd.DataFrame(rows, columns=["code", "date", "r", "w", "sector", "name"])
    links = pd.DataFrame({"code": ["mine1", "mine2", "p00"], "key": ["JM", "JM", "JM"]})
    f = ex.build(frame, "t", price, links=links)
    e = ex.external(f, "mine1")
    assert e["name"] == "焦煤" and e["move"] == pytest.approx(price.JM.iloc[-1] / price.JM.iloc[-21] - 1)
    assert ex.external(f, "stranger") is None and ex.external(f, "p00") is None        # 没联系的不说；有联系但走势不像的也不说
    assert ex.external(ex.build(frame, "t", price), "mine1") is None                   # 没有对应表：不出现
    late = ex.build(frame, "t", price.iloc[:-5], links=links)
    assert ex.external(late, "mine1")["move"] is None                                  # 期货数据没跟上：不报近期涨跌
    monkeypatch.setattr(ex, "factors", lambda store: f)
    g = ex.group(None, ["mine1", "mine2", "p01"])
    assert g["goods"] == [{"name": "焦煤", "up": True, "n": 2, "stocks": ["mine1", "mine2"]}] and "2 只都明显跟着焦煤走" in g["summary"]


def test_fetch_links_all_or_nothing():
    from sixiang.data import extras

    class Fake:
        def __init__(self, empty=()):
            self.empty = empty

        def call(self, endpoint, body):
            assert endpoint == "stock_link"
            kind = body["stock_link"].removeprefix("商品")
            return {"tables": [] if kind in self.empty else [{"table": {"thscode": ["601088.SH"]}}, {"table": {"thscode": ["000983.SZ"]}}]}

    out = extras.fetch_links(Fake())
    assert set(out.key) == set(extras.LINK_KINDS.values()) and set(out.code) == {"sh601088", "sz000983"} and not out.duplicated().any()
    assert set(ex.LINKED) == set(extras.LINK_KINDS.values()) and set(ex.GOODS) <= set(extras.QUOTES)      # 三处的品种要对得上
    with pytest.raises(ValueError):
        extras.fetch_links(Fake(empty=("白银",)))
