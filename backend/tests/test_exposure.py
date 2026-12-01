"""它吃哪碗饭：造一批知道答案的数据，看四块能不能拆回来。"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from sixiang.analysis import exposure as ex


@pytest.fixture(scope="module")
def factors() -> ex.Factors:
    rng = np.random.default_rng(3)
    dates = pd.bdate_range("2025-01-01", periods=250)
    market = rng.normal(0, .012, len(dates))
    small = rng.normal(0, .01, len(dates))                                    # 只有小票才跟的那股情绪
    sector = {s: rng.normal(0, .015, len(dates)) for s in ("电子", "银行", "煤炭", "汽车", "医药", "传媒", "通信", "钢铁", "建材", "家电")}
    rows = []

    def add(code, name, sec, r, cap=1e10, days=len(dates)):
        for d, x in zip(dates[-days:], r[-days:]):
            rows.append((code, d, x, cap, sec, name))

    for s, f in sector.items():
        for i in range(12):
            big = i % 2 == 0
            add(f"{s}{i:02d}", f"{s}{i:02d}", s, market + f + (0 if big else 1) * small + rng.normal(0, .01, len(dates)), cap=5e10 if big else 5e9)
    add("tiny", "小盘情绪票", "传媒", market + 2 * small + rng.normal(0, .004, len(dates)), cap=2e9)
    add("follower", "跟行业的", "煤炭", sector["煤炭"] * 1.5 + rng.normal(0, .004, len(dates)))
    add("index", "跟大盘的", "银行", market * 1.2 + rng.normal(0, .003, len(dates)))
    add("contra", "反着走的", "银行", -market + rng.normal(0, .003, len(dates)))
    add("loner", "自己玩的", "电子", rng.normal(0, .02, len(dates)))
    add("newbie", "新股", "电子", market + rng.normal(0, .01, len(dates)), days=100)
    add("orphan", "没同行的", "孤行业", market + rng.normal(0, .01, len(dates)))
    rows.append(("loner", dates[0] - pd.Timedelta(days=1), 3.0, 1e10, "电子", "自己玩的"))     # 上市首日式的暴涨：不参与计算
    return ex.build(pd.DataFrame(rows, columns=["code", "date", "r", "w", "sector", "name"]), "t")


def test_parts_are_recovered(factors):
    f = factors
    assert len(f.returns) == 250 and f.base_corr is not None and 0 < f.base_corr < 1
    for code in ("follower", "index", "contra", "loner", "orphan"):
        d = ex.decompose(f, code)
        assert sum(d["shares"].values()) == pytest.approx(1) and all(v >= 0 for v in d["shares"].values()) and d["days"] == 250
    follower, index, contra, loner = (ex.decompose(f, c) for c in ("follower", "index", "contra", "loner"))
    assert follower["shares"]["industry"] > 0.6 and follower["sector"] == "煤炭"
    assert index["shares"]["market"] > 0.7 and 0.8 < index["beta"] < 1.4      # 引擎里的“大盘”是这批票自己加权出来的，不等于造数据用的那条
    assert contra["beta"] < -0.8 and contra["shares"]["market"] > 0.7          # 反着走也是“跟大盘有关”
    assert loner["shares"]["own"] > 0.9
    tiny = ex.decompose(f, "tiny")
    assert tiny["shares"]["small"] > 0.3 and tiny["small"] > 1 and ex.style_text(tiny["small"]) == "小盘股脾气" and ex.style_text(index["small"]) == "大盘股脾气"
    assert ex.decompose(f, "newbie") is None and ex.decompose(f, "nobody") is None
    assert ex.decompose(f, "orphan")["sector"] is None and ex.decompose(f, "orphan")["shares"]["industry"] == 0


def test_plain_words(factors):
    f = factors
    d = ex.decompose(f, "follower")
    assert "煤炭行业" in ex.summary(d)
    assert "它自己的事" in ex.summary(ex.decompose(f, "loner"))
    assert "反着走" in ex.beta_text(-1) and "不理大盘" in ex.beta_text(0) and "它们平均涨 1.5%" in ex.beta_text(1.5, "它们")
    assert ex.style_text(1.2) == "小盘股脾气" and ex.style_text(-0.3) == "大盘股脾气"


def test_group(factors, monkeypatch):
    monkeypatch.setattr(ex, "factors", lambda store: factors)
    assert ex.group(None, ["follower", "newbie", "nobody"]) == {"ready": False, "watch_count": 3, "n": 1, "min": 3}
    same = ex.group(None, [f"煤炭{i:02d}" for i in range(0, 10, 2)])
    mixed = ex.group(None, ["loner", "contra", "follower", "电子03"])
    assert same["ready"] and same["level"] in ("same", "close") and "5 只全是煤炭" in same["summary"] and same["sectors"][0] == {"name": "煤炭", "n": 5, "stocks": [f"煤炭{i:02d}" for i in range(0, 10, 2)]}
    assert same["corr"] > mixed["corr"] and same["calm"] < mixed["calm"]        # 同一个行业：更同涨同跌，放一起也降不了多少波动
    assert mixed["level"] == "spread" and len(mixed["items"]) == 4
    assert not {"date", "data_end", "data_version", "asof"} & set(same)          # 不向用户显示行情数据的日期和版本
