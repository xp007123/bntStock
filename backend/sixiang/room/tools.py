"""数据工具：把现有的引擎函数登记成角色可以调用的工具。

每个工具返回三样：text（给模型看的大白话，带关键数字）、card（给前端画数据卡，可以没有）、ok。
约定：工具不抛异常。取不到就返回 ok=False 和一句“这次没取到”，角色自己圆。
所有角色都能用所有工具；角色卡里的 tools 只是“爱用的”，不是限制。
加一种数据（产业链、新闻、外部 MCP）= 在这里登记一条，别处不用动。
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ..analysis.distribution import analyze, load, load_index
from ..analysis.narrative import horizon_text


@dataclass
class ToolResult:
    ok: bool
    text: str
    card: dict | None = None


@dataclass
class ToolContext:
    """工具运行时能拿到的东西。store 是行情库；jobs_root 是方法库任务的目录（只读）。"""
    store: Any
    jobs_root: Path | None = None
    cache: dict = field(default_factory=dict)      # 同一个群里，同样的调用只算一次
    picks: Any = None                              # 选股名单服务（没接上时相关工具回“取不到”）


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable[..., ToolResult]

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


REGISTRY: dict[str, Tool] = {}


def tool(name: str, description: str, properties: dict, required: list[str] | None = None):
    def deco(fn):
        REGISTRY[name] = Tool(name, description, {"type": "object", "properties": properties, "required": required or []}, fn)
        return fn
    return deco


def schemas(names: list[str] | None = None) -> list[dict]:
    return [t.schema() for n, t in REGISTRY.items() if names is None or n in names]


def run(ctx: ToolContext, name: str, args: dict) -> ToolResult:
    """执行一个工具。任何异常都变成 ok=False，不往外抛。"""
    t = REGISTRY.get(name)
    if t is None:
        return ToolResult(False, f"没有叫 {name} 的数据。")
    key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False))
    if key in ctx.cache:
        return ctx.cache[key]
    try:
        result = t.handler(ctx, **{k: v for k, v in args.items() if k in t.parameters["properties"]})
    except Exception as exc:
        result = ToolResult(False, f"这次没取到数据（{type(exc).__name__}）。")
    if result.ok:
        ctx.cache[key] = result
    return result


# ---------------------------------------------------------------- 小工具

P = lambda v, d=0: f"{v * 100:.{d}f}%"                       # noqa: E731
S = lambda v, d=1: f"{'+' if v > 0 else ''}{v * 100:.{d}f}%"  # noqa: E731

_H = {"type": "integer", "description": "看多久，单位是交易日：5=1周，21=1个月，63=3个月，126=半年。默认 21"}
_CODE = {"type": "string", "description": "股票代码或名称，如 sz002594、600519、比亚迪"}


def resolve(ctx: ToolContext, code: str) -> str:
    """模型给的可能是 sz002594、002594、比亚迪：都认。认不出就抛 KeyError，由 run() 接住。"""
    q = str(code).strip().lower().replace(".", "")
    snap = ctx.store.snapshot()
    for cand in (q, q[-2:] + q[:-2] if q[-2:] in ("sh", "sz", "bj") else q):
        if cand in snap.row_groups:
            return cand
    hits = ctx.store.search(q, limit=1)
    if hits:
        return hits[0]["code"]
    raise KeyError(code)


def _horizon(h) -> int:
    try:
        return max(1, min(250, int(h)))
    except (TypeError, ValueError):
        return 21


# ---------------------------------------------------------------- 工具

@tool("stock_outlook", "查一只股票接下来一段时间涨的可能有多大：和现在走势相似的历史时候，后来是涨是跌、平均涨跌多少、运气最差的一成会亏多少；并对照它不挑时候的情况。",
      {"code": _CODE, "horizon": _H}, ["code"])
def stock_outlook(ctx: ToolContext, code: str, horizon: int = 21) -> ToolResult:
    h = _horizon(horizon)
    a = analyze(load(ctx.store.snapshot(), resolve(ctx, code)), h)
    sim, base = a["similar"], a["all"]
    text = (f"{a['name']}，截至 {a['asof']} 收盘 {a['close']:.2f}。历史上和现在走势相似的 {sim['n']} 个时候，{horizon_text(h)}后在涨的占 {P(sim['up_prob'])}"
            f"（它不挑时候是 {P(base['up_prob'])}），平均 {S(sim['mean'])}，一半情况好于 {S(sim['median'])}，"
            f"运气最差的一成亏 {P(abs(sim['p10']), 1)} 以上，最好的一成赚 {P(sim['p90'], 1)} 以上。只是历史统计。")
    return ToolResult(True, text, {"type": "outlook", "code": a["code"], "name": a["name"], "horizon": h, "asof": a["asof"],
                                   "prob": sim["up_prob"], "base_prob": base["up_prob"], "mean": sim["mean"],
                                   "p10": sim["p10"], "p90": sim["p90"], "n": sim["n"]})


@tool("stock_recent", "查一只股票最近的走势：近 1 周、1 个月、3 个月涨跌，离一年内高点和低点多远，最近成交是放量还是缩量，波动大不大。",
      {"code": _CODE}, ["code"])
def stock_recent(ctx: ToolContext, code: str) -> ToolResult:
    c = resolve(ctx, code)
    sf = load(ctx.store.snapshot(), c)
    df = sf.df
    close = df.close
    ret = lambda n: float(close.iloc[-1] / close.iloc[-1 - n] - 1) if len(close) > n else None  # noqa: E731
    year = close.iloc[-250:]
    off_high, off_low = float(close.iloc[-1] / year.max() - 1), float(close.iloc[-1] / year.min() - 1)
    vol_ratio = float(df.volume.iloc[-5:].mean() / df.volume.iloc[-60:].mean()) if len(df) >= 60 and df.volume.iloc[-60:].mean() else None
    r5, r20, r60 = ret(5), ret(20), ret(60)
    day = float(close.iloc[-1] / close.iloc[-2] - 1) if len(close) > 1 else 0.0
    sector = ctx.store.security(c).get("sector") or "未分类"
    parts = [f"{sf.name}（{sector}），{df.date.iloc[-1]:%Y-%m-%d} 收盘 {float(df.raw_close.iloc[-1]):.2f}，当天 {S(day, 2)}"]
    parts.append("；".join(f"近{n}{S(v)}" for n, v in (("1周", r5), ("1个月", r20), ("3个月", r60)) if v is not None))
    parts.append(f"比一年内最高点低 {P(abs(off_high))}，比最低点高 {P(off_low)}")
    if vol_ratio is not None:
        parts.append(f"最近 5 天成交量是前 60 天均量的 {vol_ratio:.1f} 倍（{'放量' if vol_ratio > 1.3 else '缩量' if vol_ratio < 0.7 else '量能平平'}）")
    return ToolResult(True, "。".join(parts) + "。",
                      {"type": "recent", "code": c, "name": sf.name, "sector": sector, "date": f"{df.date.iloc[-1]:%Y-%m-%d}",
                       "close": float(df.raw_close.iloc[-1]), "day": day, "r5": r5, "r20": r20, "r60": r60,
                       "off_high": off_high, "off_low": off_low, "vol_ratio": vol_ratio})


@tool("stock_financials", "查一家公司的基本面和估值：市盈率、市净率、总市值、负债率，最近一期营收和净利润的同比增长。",
      {"code": _CODE}, ["code"])
def stock_financials(ctx: ToolContext, code: str) -> ToolResult:
    c = resolve(ctx, code)
    fin = ctx.store.financials(c)
    name = ctx.store.security(c)["name"]
    v = fin.get("valuation") if fin.get("available") else None
    if not v:
        return ToolResult(False, f"{name} 暂时没有财务数据。")
    latest = fin["reports"][0] if fin.get("reports") else None
    yoy = (latest or {}).get("yoy", {})
    rev = yoy.get("R_operating_total_revenue", yoy.get("R_revenue"))
    np_ = yoy.get("R_np_atoopc")
    pe = "亏损，算不出市盈率" if v.get("ttm_loss") else (f"市盈率（TTM）{v['pe_ttm']:.1f} 倍" if v.get("pe_ttm") else "市盈率暂缺")
    parts = [f"{name}：{pe}"]
    if v.get("pb"):
        parts.append(f"市净率 {v['pb']:.2f} 倍")
    if v.get("total_mcap"):
        parts.append(f"总市值 {v['total_mcap'] / 1e8:,.0f} 亿")
    if v.get("debt_ratio") is not None:
        parts.append(f"资产负债率 {P(v['debt_ratio'])}")
    if latest:
        growth = "，".join(f"{label}同比 {S(val, 0)}" for label, val in (("营收", rev), ("归母净利润", np_)) if val is not None)
        parts.append(f"最新一期（{latest['date']} 报告期，{latest['published']} 披露）{growth or '同比数据暂缺'}")
    return ToolResult(True, "，".join(parts) + f"。只用了 {fin['asof']} 之前已披露的财报。",
                      {"type": "financials", "code": c, "name": name, "asof": fin["asof"], "pe_ttm": v.get("pe_ttm"), "ttm_loss": bool(v.get("ttm_loss")),
                       "pb": v.get("pb"), "total_mcap": v.get("total_mcap"), "debt_ratio": v.get("debt_ratio"),
                       "report": latest and latest["date"], "revenue_yoy": rev, "profit_yoy": np_})


@tool("option_outlook", "查一个场外平值看涨期权值不值：按给定的期权费，历史上相似的时候能回本的比例，以及扣掉期权费后平均赚还是亏。",
      {"code": _CODE, "horizon": _H, "fee": {"type": "number", "description": "期权费，占本金的比例，如 0.075 表示 7.5%"}}, ["code", "fee"])
def option_outlook(ctx: ToolContext, code: str, fee: float, horizon: int = 63) -> ToolResult:
    h, fee = _horizon(horizon), float(fee)
    if fee > 1:
        fee /= 100           # 模型有时会把 7.5% 写成 7.5
    a = analyze(load(ctx.store.snapshot(), resolve(ctx, code)), h, fee)
    sim, base = a["similar"], a["all"]
    text = (f"{a['name']} {horizon_text(h)}平值看涨，期权费 {P(fee, 1)}：相似的 {sim['n']} 个时候里能回本的占 {P(sim['breakeven_prob'])}"
            f"（不挑时候是 {P(base['breakeven_prob'])}），扣掉期权费后平均 {S(sim['payoff_mean'])}，最差就是亏掉全部期权费。")
    return ToolResult(True, text, {"type": "option", "code": a["code"], "name": a["name"], "horizon": h, "fee": fee, "asof": a["asof"],
                                   "prob": sim["breakeven_prob"], "base_prob": base["breakeven_prob"], "payoff_mean": sim["payoff_mean"], "n": sim["n"]})


@tool("market_outlook", "查大盘现在什么状态：指数最近涨跌，以及历史上相似的时候之后涨的可能。",
      {"index": {"type": "string", "description": "指数代码，默认上证指数 sh000001；沪深300 是 sh000300，创业板指是 sz399006"}, "horizon": _H})
def market_outlook(ctx: ToolContext, index: str = "sh000001", horizon: int = 21) -> ToolResult:
    h = _horizon(horizon)
    code = str(index or "sh000001").strip().lower()
    a = analyze(load_index(ctx.store, code), h)
    st, sim, base = a["state"], a["similar"], a["all"]
    text = (f"{a['name']}，截至 {a['asof']} 收于 {a['close']:.2f}，近 20 个交易日 {S(st['r20'])}，比 60 日均线{'高' if st['pos60'] >= 0 else '低'} {P(abs(st['pos60']), 1)}。"
            f"历史上相似的 {sim['n']} 个时候，{horizon_text(h)}后在涨的占 {P(sim['up_prob'])}（不挑时候是 {P(base['up_prob'])}），平均 {S(sim['mean'])}。")
    return ToolResult(True, text, {"type": "outlook", "code": a["code"], "name": a["name"], "horizon": h, "asof": a["asof"], "index": True,
                                   "prob": sim["up_prob"], "base_prob": base["up_prob"], "mean": sim["mean"], "p10": sim["p10"], "p90": sim["p90"], "n": sim["n"]})


@tool("compare_stocks", "两只股票对着看：同样的期限，各自历史上相似的时候之后涨的可能，谁高谁低。",
      {"a": _CODE, "b": _CODE, "horizon": _H}, ["a", "b"])
def compare_stocks(ctx: ToolContext, a: str, b: str, horizon: int = 21) -> ToolResult:
    h = _horizon(horizon)
    snap = ctx.store.snapshot()
    rows = [analyze(load(snap, resolve(ctx, x)), h) for x in (a, b)]
    text = "；".join(f"{r['name']}：{horizon_text(h)}后在涨的占 {P(r['similar']['up_prob'])}（平时 {P(r['all']['up_prob'])}），平均 {S(r['similar']['mean'])}" for r in rows)
    return ToolResult(True, text + "。都是历史统计。",
                      {"type": "compare", "horizon": h, "items": [{"code": r["code"], "name": r["name"], "prob": r["similar"]["up_prob"],
                                                                  "base_prob": r["all"]["up_prob"], "mean": r["similar"]["mean"]} for r in rows]})


@tool("method_hits", "查这只股票今天符合方法库里的哪几种买法（放量突破、均线金叉、缩量回踩等），以及这些买法历史上出现之后大多怎么样。",
      {"code": _CODE}, ["code"])
def method_hits(ctx: ToolContext, code: str) -> ToolResult:
    c = resolve(ctx, code)
    name = ctx.store.security(c)["name"]
    snap = ctx.store.snapshot()
    if not ctx.jobs_root or not ctx.jobs_root.exists():
        return ToolResult(False, "方法库的结果现在取不到。")
    hits, checked = [], 0
    seen: set[str] = set()
    metas = []
    for p in ctx.jobs_root.glob("*/meta.json"):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if m.get("system") and m.get("status") == "completed" and snap.same_market(m.get("data_version", "")):
            metas.append((m.get("created", ""), m, p.parent))
    for _, m, folder in sorted(metas, key=lambda x: x[0], reverse=True):
        if m["rule_hash"] in seen:
            continue
        seen.add(m["rule_hash"])
        try:
            r = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        checked += 1
        rows = [x for x in r.get("summary", []) if x.get("valid")]
        row = min(rows, key=lambda x: abs(x["horizon"] - 10)) if rows else None
        if any(s["code"] == c for s in r.get("selected", [])):
            hits.append({"method": m["name"], "horizon": row and row["horizon"], "win_rate": row and row["win_rate"],
                         "excess": row and row["excess_mean"], "events": r.get("deduplicated_events")})
    if not checked:
        return ToolResult(False, "方法库今天还没算好。")
    if not hits:
        return ToolResult(True, f"{name} 今天不符合方法库里 {checked} 种常见买法中的任何一种。", {"type": "methods", "code": c, "name": name, "checked": checked, "hits": []})
    desc = "；".join(f"“{x['method']}”（历史上出现 {x['events']:,} 次，之后 {x['horizon']} 天在涨的占 {P(x['win_rate'])}，比同一天随便买"
                    f"{'多赚' if (x['excess'] or 0) > 0 else '少赚'} {abs(x['excess'] or 0) * 100:.1f} 个百分点）" for x in hits)
    return ToolResult(True, f"{name} 今天符合：{desc}。", {"type": "methods", "code": c, "name": name, "checked": checked, "hits": hits})


@tool("pick_list", "查这只股票最近有没有进平台的量化选股名单（“竞价先锋”：开盘前集合竞价抢得最凶的 10 只；“趋势之王”：看公司质地的中线名单），以及这份名单过去的表现。",
      {"code": {"type": "string", "description": "股票代码或名称"}}, ["code"])
def pick_list(ctx: ToolContext, code: str) -> ToolResult:
    c = resolve(ctx, code)
    name = ctx.store.security(c)["name"]
    if ctx.picks is None:
        return ToolResult(False, "选股名单现在取不到。")
    hit = ctx.picks.of_stock(c)
    if not hit:
        return ToolResult(True, f"{name} 不在最近一次的选股名单里。", {"type": "picks", "code": c, "name": name, "hit": None})
    h = hit.get("headline") or {}
    text = f"{name} 在 {hit['date']} 进了“{hit['name']}”名单，排第 {hit['rank']} 名"
    if hit.get("auction_pct") is not None:
        text += f"，集合竞价涨了 {S(hit['auction_pct'])}"
    if hit.get("facts"):
        text += "。" + "；".join(hit["facts"])
    elif h:
        text += (f"。这份名单过去 {h['days']} 个交易日里：当天封住涨停的占 {P(h['sealed_rate'], 1)}（全市场是 {P(h['market_sealed_rate'] or 0, 1)}）")
    return ToolResult(True, text + "。", {"type": "picks", "code": c, "name": name, "hit": hit})


def _limit_ratio(code: str, name: str) -> float:
    """涨停幅度：创业板、科创板 20%，北交所 30%，ST 5%，其余 10%。"""
    if "ST" in (name or "").upper():
        return 1.05
    return 1.2 if code.startswith(("sz30", "sh68")) else 1.3 if code.startswith("bj") else 1.1


@tool("limit_up_history", "查这只股票过去三年涨停过多少次，它历史上涨停之后第二天、一周后大多怎么样，以及现在是不是在连板。聊涨停、打板、接力、第二天怎么走的时候用。",
      {"code": _CODE}, ["code"])
def limit_up_history(ctx: ToolContext, code: str) -> ToolResult:
    import pandas as pd
    c = resolve(ctx, code)
    raw = pd.DataFrame(ctx.store.daily(c, adjust="none", limit=750)["bars"])      # 认涨停用不复权的真实价格
    adj = pd.DataFrame(ctx.store.daily(c, adjust="qfq", limit=750)["bars"])       # 算之后的涨跌用前复权
    name = str(raw.name.iloc[-1])
    limit = [int(p * _limit_ratio(c, n) * 100 + 0.5 + 1e-6) / 100 for p, n in zip(raw.prev_close, raw.name)]
    up = (raw.close >= pd.Series(limit) - 0.001) & (raw.prev_close > 0)
    streak = 0
    for v in reversed(up.tolist()):
        if not v:
            break
        streak += 1
    nxt, week = adj.close.shift(-1) / adj.close - 1, adj.close.shift(-5) / adj.close - 1
    n, n1, n5 = int(up.sum()), nxt[up].dropna(), week[up].dropna()
    date = str(raw.date.iloc[-1])
    parts = [f"{name} 最近 {len(raw)} 个交易日里涨停过 {n} 次"]
    if len(n1):
        parts.append(f"涨停之后第二天收盘还在涨的有 {int((n1 > 0).sum())} 次（{P((n1 > 0).mean())}），第二天平均 {S(n1.mean())}"
                     + (f"；一周后平均 {S(n5.mean())}，还在涨的占 {P((n5 > 0).mean())}" if len(n5) else ""))
        if len(n1) < 10:
            parts.append("次数不多，只能当参考")
    parts.append(f"最新一天（{date}）是涨停，已经连着 {streak} 天涨停" if streak else f"最新一天（{date}）没有涨停")
    return ToolResult(True, "。".join(parts) + "。",
                      {"type": "limitup", "code": c, "name": name, "days": int(len(raw)), "n": n, "date": date, "streak": streak,
                       "next_n": int(len(n1)), "next_up": float((n1 > 0).mean()) if len(n1) else None, "next_mean": float(n1.mean()) if len(n1) else None,
                       "week_up": float((n5 > 0).mean()) if len(n5) else None, "week_mean": float(n5.mean()) if len(n5) else None})


@tool("sector_today", "查这只股票在它所属行业里的位置：最新一天这个行业多少只在涨、几只涨停、它的涨幅排第几、行业里涨得最多的是谁。聊板块、龙头、跟风、主线的时候用。",
      {"code": _CODE}, ["code"])
def sector_today(ctx: ToolContext, code: str) -> ToolResult:
    c = resolve(ctx, code)
    meta = ctx.store.security(c)
    sector = meta.get("sector")
    if not sector:
        return ToolResult(False, "这只股票没有行业分类，查不了板块。")
    _, cur = ctx.store._current()
    df = cur.execute("""SELECT d.code, d.name, d.close / d.prev_close - 1 AS pct FROM daily d JOIN securities s ON s.code = d.code
                        WHERE s.sector_l1 = ? AND CAST(d.date AS VARCHAR) = ? AND d.prev_close > 0 ORDER BY pct DESC""",
                     [sector, meta["last_date"]]).df()
    if c not in set(df.code):
        return ToolResult(False, "这只股票最新一天没有行情，查不了板块。")
    lim = sum(pct >= _limit_ratio(k, n) - 1 - 0.003 for k, n, pct in zip(df.code, df.name, df.pct))
    rank = int(df.index[df.code == c][0]) + 1
    mine = float(df.pct[df.code == c].iloc[0])
    name = str(df.name[df.code == c].iloc[0])
    top = [{"code": k, "name": n, "pct": float(p)} for k, n, p in zip(df.code[:3], df.name[:3], df.pct[:3])]
    text = (f"{name} 属于{sector}。{meta['last_date']} 这个行业 {len(df)} 只股票里 {int((df.pct > 0).sum())} 只上涨、{int(lim)} 只涨停，"
            f"涨幅居中的那只是 {S(float(df.pct.median()))}。{name} 当天 {S(mine)}，在行业里排第 {rank}。"
            f"涨得最多的：{'、'.join(t['name'] + ' ' + S(t['pct']) for t in top)}。")
    return ToolResult(True, text, {"type": "sector", "code": c, "name": name, "sector": sector, "date": meta["last_date"], "n": int(len(df)),
                                   "up": int((df.pct > 0).sum()), "limit": int(lim), "median": float(df.pct.median()), "pct": mine, "rank": rank, "top": top})


@tool("stock_exposure", "查这只股票“吃哪碗饭”：最近一年它每天的涨跌，有多少是跟着大盘、跟着小盘股情绪、跟着所在行业，多少是它自己的事；大盘涨 1% 它平均涨多少。"
      "聊这只票到底在赌什么、和大盘什么关系、是不是行业的影子、能不能分散风险的时候用。只描述过去一年，不预测。",
      {"code": _CODE}, ["code"])
def stock_exposure(ctx: ToolContext, code: str) -> ToolResult:
    from ..analysis import exposure

    c = resolve(ctx, code)
    d = exposure.stock(ctx.store, c)
    if not d:
        return ToolResult(False, "这只股票上市不久或停牌太多，最近一年的交易日不够，算不了它跟着什么走。")
    sh = d["shares"]
    crowd_card, crowd_text = None, ""
    if d["sector"]:
        from ..analysis import crowd
        try:
            crowd_card = crowd.sector(ctx.store, d["sector"])
        except Exception:      # noqa: BLE001 —— 拥挤度算不出来不影响这张卡
            crowd_card = None
        if crowd_card:
            crowd_text = crowd.text(crowd_card)
    from ..analysis import heat
    try:
        fame = heat.stock(ctx.store, c)
    except Exception:      # noqa: BLE001 —— 人气取不出来不影响这张卡
        fame = None
    ext = d.get("external")
    good = f"{ext['name']}主力合约近 20 个交易日{'涨' if ext['move'] >= 0 else '跌'}了 {abs(ext['move']) * 100:.1f}%。" if ext and ext.get("move") is not None else ""
    text = (f"{d['name']} 最近一年（{d['days']} 个交易日）每天的涨跌里：跟着大盘的占 {P(sh['market'])}，跟着小盘股情绪的占 {P(sh['small'])}，"
            + (f"跟着{d['sector']}行业的占 {P(sh['industry'])}，" if d["sector"] else "")
            + f"它自己的事占 {P(sh['own'])}。{d['summary']}它偏{d['style']}。{good}{crowd_text}{heat.text(fame) if fame else ''}这只是过去一年的样子，不代表以后。")
    return ToolResult(True, text, {"type": "exposure", "code": c, "name": d["name"], "sector": d["sector"], "days": d["days"], "shares": sh,
                                   "beta": d["beta"], "small": d["small"], "lead": d["lead"], "style": d["style"], "summary": d["summary"],
                                   "external": d.get("external"), "crowd": crowd_card, "heat": fame})


# ---------------------------------------------------------------- 来自 MCP 数据服务的（日线里没有的）
# 实时行情、概念、资金流、历史估值。没配 SIXIANG_MCP_MARKET_URL 时这几个工具回“取不到”，角色照常说话。

def _mcp():
    from ..data import mcp
    client = mcp.market()
    if client is None:
        raise LookupError("没有接 MCP 数据服务")
    return mcp, client


def _yi(v: float) -> str:
    return f"{'+' if v > 0 else ''}{v / 1e8:.2f} 亿"


def _now_cn():
    import datetime as dt
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8)))


_DULL_TAGS = {"深股通", "沪股通", "融资融券", "转融券标的", "标普道琼斯A股", "MSCI概念", "富时罗素概念", "富时罗素概念股"}


@tool("stock_live", "查一只股票此刻的实时行情：现价、今天涨跌幅、今天最高最低、成交额。盘中聊“现在怎么样”“今天走势”的时候用；收盘后拿到的是当天收盘的数。",
      {"code": _CODE}, ["code"])
def stock_live(ctx: ToolContext, code: str) -> ToolResult:
    mcp, _ = _mcp()
    c = resolve(ctx, code)
    q = mcp.quotes([c]).get(c)
    if not q:
        return ToolResult(False, "这只股票现在没有实时报价。")
    name = ctx.store.security(c)["name"]
    text = (f"{name} 现在 {q['latest']:.2f}" + (f"（今天 {S(q['change'], 2)}）" if q["change"] is not None else "")
            + (f"，今天最高 {q['high']:.2f}、最低 {q['low']:.2f}" if q.get("high") and q.get("low") else "")
            + (f"，成交 {q['amount'] / 1e8:.1f} 亿" if q.get("amount") else "") + f"。报价时间 {str(q.get('time') or '')[5:16]}。")
    return ToolResult(True, text, {"type": "live", "code": c, "name": name, **q})


@tool("stock_concepts", "查一只股票的细分行业和它身上的概念标签（比如“钛白粉概念”“宁德时代概念”）。聊题材、炒作逻辑、它算哪个板块的时候用。",
      {"code": _CODE}, ["code"])
def stock_concepts(ctx: ToolContext, code: str) -> ToolResult:
    mcp, client = _mcp()
    c = resolve(ctx, code)
    stocks = client.call("get_stock_reference", {"symbols": [mcp.symbol(c)]}, ttl=6 * 3600).get("stocks") or []
    if not stocks:
        return ToolResult(False, "没查到这只股票的概念。")
    s = stocks[0]
    tags = [t for t in s.get("concepts") or [] if t not in _DULL_TAGS]
    name = s.get("stockName") or ctx.store.security(c)["name"]
    text = f"{name} 的细分行业是{s.get('industry') or '未分类'}。" + (f"身上的概念：{'、'.join(tags[:10])}" + (f" 等 {len(tags)} 个。" if len(tags) > 10 else "。") if tags else "没有概念标签。")
    return ToolResult(True, text, {"type": "concepts", "code": c, "name": name, "industry": s.get("industry"), "concepts": tags[:12], "total": len(tags)})


@tool("money_flow", "查一只股票最近 5 个交易日的资金流向：每天资金净流入多少。聊主力、资金进出、有没有人在买的时候用。",
      {"code": _CODE}, ["code"])
def money_flow(ctx: ToolContext, code: str) -> ToolResult:
    import datetime as dt
    mcp, client = _mcp()
    c = resolve(ctx, code)
    today = _now_cn().date()
    data = client.call("get_daily_money_flow", {"symbols": [mcp.symbol(c)], "startDate": (today - dt.timedelta(days=14)).isoformat(), "endDate": today.isoformat(),
                                                "orderSize": "ALL", "metrics": ["ths_net_inflow_amt_stock"]}, ttl=120)
    days = [{"date": b["tradeDate"], "net": b.get("ths_net_inflow_amt_stock"), "big": b.get("ths_dde_stock")} for b in data.get("bars") or []]
    days = [d for d in days if d["net"] is not None][-5:]
    if not days:
        return ToolResult(False, "这只股票最近没有资金流数据。")
    name = ctx.store.security(c)["name"]
    net = sum(d["net"] for d in days)
    bigs = [d["big"] for d in days if d["big"] is not None]
    last = days[-1]
    text = (f"{name} 最近 {len(days)} 个交易日资金净流入合计 {_yi(net)}，其中 {sum(d['net'] > 0 for d in days)} 天是净流入"
            + (f"；大单净额合计 {_yi(sum(bigs))}" if bigs else "")
            + f"。最新一天（{last['date'][5:]}）净流入 {_yi(last['net'])}" + (f"，大单净额 {_yi(last['big'])}" if last["big"] is not None else "") + "。口径是同花顺的。")
    return ToolResult(True, text, {"type": "flow", "code": c, "name": name, "days": days, "net": net, "big": sum(bigs) if bigs else None})


@tool("hot_concepts", "查今天哪些概念板块最强：涨幅最大的几个、主力资金流入最多的几个。聊今天的主线、热点、资金去哪了的时候用。", {}, [])
def hot_concepts(ctx: ToolContext) -> ToolResult:
    _, client = _mcp()
    now = _now_cn()
    data = client.call("get_cn_sector_snapshot", {"asOf": now.isoformat(timespec="seconds"), "asOfSlot": "POST_MARKET", "topN": 5}, ttl=60)
    r = data.get("rankings") or {}
    up = [{"name": x["name"], "value": x["value"] / 100} for x in r.get("topGainers") or []]
    inflow = [{"name": x["name"], "value": x["value"]} for x in r.get("topMainNetInflows") or []]
    if not up and not inflow:
        return ToolResult(False, "今天的概念板块排名还没有。")
    text = (f"今天的概念板块（{str(data.get('latestQuoteTime') or '')[5:16]}，共 {data.get('universeCount')} 个）。"
            + (f"涨得最多的：{'、'.join(x['name'] + ' ' + S(x['value']) for x in up)}。" if up else "")
            + (f"主力资金流入最多的：{'、'.join(x['name'] + ' ' + _yi(x['value']) for x in inflow)}。" if inflow else ""))
    return ToolResult(True, text, {"type": "boards", "time": data.get("latestQuoteTime"), "up": up, "inflow": inflow})


@tool("valuation_position", "查一只股票现在的市盈率、市净率，在它自己最近一年多里算高还是低（比多少比例的日子高）。聊估值贵不贵、便不便宜的时候用。",
      {"code": _CODE}, ["code"])
def valuation_position(ctx: ToolContext, code: str) -> ToolResult:
    import datetime as dt
    mcp, client = _mcp()
    c = resolve(ctx, code)
    today = _now_cn().date()
    data = client.call("get_stock_valuation_history", {"symbols": [mcp.symbol(c)], "startDate": (today - dt.timedelta(days=495)).isoformat(),
                                                       "endDate": today.isoformat(), "metrics": ["PE_TTM", "PB_LATEST"]}, ttl=3600)
    bars = data.get("bars") or []
    name = ctx.store.security(c)["name"]
    parts, card = [], {"type": "valuation", "code": c, "name": name, "days": len(bars)}
    for key, label, field in (("PE_TTM", "市盈率", "pe"), ("PB_LATEST", "市净率", "pb")):
        vals = [b[key] for b in bars if b.get(key) is not None]
        if len(vals) < 60:
            continue
        now = vals[-1]
        if now <= 0:
            parts.append(f"{label}是负的（亏损），没法比高低")
            continue
        pos = sum(v < now for v in vals if v > 0) / max(1, sum(v > 0 for v in vals))
        parts.append(f"{label} {now:.1f} 倍，比最近 {len(vals)} 个交易日里 {P(pos)} 的日子高（这段时间最低 {min(v for v in vals if v > 0):.1f}、最高 {max(vals):.1f}）")
        card.update({field: now, f"{field}_pos": pos, f"{field}_min": min(v for v in vals if v > 0), f"{field}_max": max(vals)})
    if not parts:
        return ToolResult(False, "这只股票的历史估值数据不够。")
    return ToolResult(True, f"{name}：" + "；".join(parts) + "。", card)


# ---------------------------------------------------------------- 新闻、解禁、龙虎榜、人气股、盈利预测（Python 的几个 MCP 服务）

def _server(name: str):
    from ..data import mcp
    client = mcp.server(name)
    if client is None:
        raise LookupError(f"没有接 {name} 数据服务")
    return client


def _ticker(code: str) -> str:
    return code[2:]


@tool("stock_news", "查一只股票最近十天的新闻和公告标题（回购、业绩、重组、减持这类）。聊消息面、催化剂、最近出了什么事的时候用。", {"code": _CODE}, ["code"])
def stock_news(ctx: ToolContext, code: str) -> ToolResult:
    import datetime as dt
    client = _server("news")
    c = resolve(ctx, code)
    today = _now_cn().date()
    data = client.call("search_company_news", {"ticker": _ticker(c), "start_date": (today - dt.timedelta(days=10)).isoformat(), "end_date": today.isoformat()}, ttl=600)
    name = ctx.store.security(c)["name"]
    items, seen = [], []
    for it in data.get("items") or []:
        title = (it.get("title") or "").strip()
        # 同一件事各家媒体都发一遍：标题前 8 个字一样的只留一条；只是在长名单里顺带提到这只票的不要
        if not title or any(title[:8] == s[:8] for s in seen) or (name not in title and name not in (it.get("summary") or "")[:60]):
            continue
        seen.append(title)
        items.append({"title": title, "summary": (it.get("summary") or "").strip()[:90], "source": it.get("source"), "date": (it.get("published_at") or "")[:10], "url": it.get("url")})
    items = items[:5]
    if not items:
        return ToolResult(True, f"{name} 最近十天没有查到和它直接有关的新闻。", {"type": "news", "code": c, "name": name, "items": []})
    text = f"{name} 最近十天的新闻：" + "；".join(f"{i['date'][5:]}《{i['title']}》{('：' + i['summary']) if n == 0 else ''}" for n, i in enumerate(items)) + "。"
    return ToolResult(True, text, {"type": "news", "code": c, "name": name, "items": items})


@tool("lockup", "查一只股票未来三个月有没有限售股解禁，以及最近一次解禁是什么时候。聊风险、抛压的时候用。", {"code": _CODE}, ["code"])
def lockup(ctx: ToolContext, code: str) -> ToolResult:
    client = _server("lockup")
    c = resolve(ctx, code)
    data = client.call("get_lockup_expiry", {"ticker": _ticker(c), "trade_date": _now_cn().date().isoformat(), "forward_days": 90}, ttl=3600)
    name = ctx.store.security(c)["name"]
    up = [{"date": x.get("free_date"), "kind": x.get("share_type")} for x in data.get("upcoming") or [] if x.get("free_date")]
    last = next(({"date": x.get("free_date"), "kind": x.get("share_type")} for x in data.get("history") or [] if x.get("free_date")), None)
    text = (f"{name} 未来 90 天有 {len(up)} 次解禁：" + "、".join(f"{u['date']}（{u['kind']}）" for u in up[:3]) + "。" if up else f"{name} 未来 90 天没有限售股解禁。")
    if last:
        text += f"最近一次解禁是 {last['date']}（{last['kind']}）。"
    return ToolResult(True, text, {"type": "lockup", "code": c, "name": name, "upcoming": up[:5], "last": last})


@tool("dragon_tiger", "查一只股票最近 30 天有没有上龙虎榜：上了几次、为什么上、机构是净买还是净卖、买得最多的是哪几个席位。聊游资、机构、谁在买的时候用。",
      {"code": _CODE}, ["code"])
def dragon_tiger(ctx: ToolContext, code: str) -> ToolResult:
    client = _server("hot")
    c = resolve(ctx, code)
    data = client.call("get_dragon_tiger_board", {"ticker": _ticker(c), "trade_date": _now_cn().date().isoformat(), "look_back_days": 30}, ttl=1800)
    name = ctx.store.security(c)["name"]
    n = int(data.get("appearance_count") or 0)
    if not n:
        return ToolResult(True, f"{name} 最近 30 天没有上过龙虎榜。", {"type": "dragon", "code": c, "name": name, "n": 0})
    apps = data.get("appearances") or []
    inst = (data.get("institutional_activity") or {}).get("net") or 0.0          # 万元
    seats = [{"seat": s.get("seat"), "net": s.get("net")} for s in (data.get("buy_seats") or [])[:3] if s.get("seat")]
    wan = lambda v: f"{'+' if v > 0 else ''}{v / 10000:.2f} 亿" if abs(v) >= 10000 else f"{'+' if v > 0 else ''}{v:.0f} 万"  # noqa: E731
    text = (f"{name} 最近 30 天上了 {n} 次龙虎榜，最近一次是 {data.get('latest_date')}" + (f"（{apps[0].get('reason')}）" if apps and apps[0].get("reason") else "")
            + f"。那天机构合计净买入 {wan(inst)}" + ("，买得最多的席位：" + "、".join(s["seat"] for s in seats) if seats else "") + "。")
    return ToolResult(True, text, {"type": "dragon", "code": c, "name": name, "n": n, "latest": data.get("latest_date"),
                                   "reason": apps[0].get("reason") if apps else None, "inst_net": inst * 10000, "seats": seats})


@tool("hot_stocks", "查今天的人气股榜单：哪些股票最受关注，各自是因为什么题材。聊今天市场在炒什么、哪只是人气龙头的时候用。", {}, [])
def hot_stocks(ctx: ToolContext) -> ToolResult:
    client = _server("hot")
    data = client.call("get_hot_stocks", {"curr_date": ""}, ttl=300)
    stocks = [{"code": s.get("code"), "name": s.get("name"), "reason": s.get("reason")} for s in data.get("stocks") or [] if s.get("name")][:10]
    if not stocks:
        return ToolResult(False, "今天的人气股榜单还没有。")
    themes = sorted((data.get("theme_frequency") or {}).items(), key=lambda kv: -kv[1])[:5] if isinstance(data.get("theme_frequency"), dict) else []
    text = (f"今天（{data.get('curr_date')}）的人气股：" + "；".join(f"{s['name']}（{s['reason']}）" for s in stocks[:8]) + "。"
            + (f"出现最多的题材：{'、'.join(k for k, _ in themes)}。" if themes else ""))
    return ToolResult(True, text, {"type": "hot", "date": data.get("curr_date"), "stocks": stocks, "themes": [k for k, _ in themes]})


@tool("profit_forecast", "查分析师对一家公司未来两三年每股收益的预测，以及按预测算的市盈率。聊成长性、业绩预期、明年值多少钱的时候用。", {"code": _CODE}, ["code"])
def profit_forecast(ctx: ToolContext, code: str) -> ToolResult:
    client = _server("fund")
    c = resolve(ctx, code)
    data = client.call("get_profit_forecast", {"ticker": _ticker(c)}, ttl=3600)
    name = ctx.store.security(c)["name"]
    years = [y for y in data.get("years") or [] if y.get("eps_mean_yuan") is not None][:3]
    if not years:
        return ToolResult(True, f"{name} 没有分析师给出盈利预测。", {"type": "forecast", "code": c, "name": name, "years": []})
    few = min(int(y.get("analyst_count") or 0) for y in years)
    fpe = data.get("forward_pe")
    text = (f"{name} 的分析师预测：" + "，".join(f"{y['year']} 年每股收益 {y['eps_mean_yuan']:.2f} 元" for y in years)
            + (f"。按 {years[0]['year']} 年的预测算，市盈率 {fpe:.1f} 倍" if fpe else "")
            + f"。{'只有 ' + str(few) + ' 位分析师在看，参考价值有限。' if few < 3 else '至少有 ' + str(few) + ' 位分析师给了预测。'}")
    return ToolResult(True, text, {"type": "forecast", "code": c, "name": name, "analysts": few, "forward_pe": fpe,
                                   "years": [{"year": y["year"], "eps": y["eps_mean_yuan"], "n": y.get("analyst_count")} for y in years]})


# ---------------------------------------------------------------- 大盘：今天的指数、隔夜美股、涨跌家数

@tool("market_today", "查今天 A 股几个主要指数的表现（上证、深证、创业板、沪深300、中证500、中证1000）和大盘股小盘股谁更强。聊今天大盘、风格、指数的时候用。", {}, [])
def market_today(ctx: ToolContext) -> ToolResult:
    _, client = _mcp()
    data = client.call("get_cn_market_snapshot", {"asOf": _now_cn().isoformat(timespec="seconds"), "asOfSlot": "POST_MARKET"}, ttl=60)
    idx = [{"name": i["name"], "last": i.get("last"), "change": i["changePct"] / 100} for i in data.get("indices") or [] if i.get("changePct") is not None]
    if not idx:
        return ToolResult(False, "今天的指数快照还没有。")
    cross = data.get("crossSection") or {}
    gap = cross.get("smallMinusLargePct")
    when = str((data.get("indices") or [{}])[0].get("observedAt") or "")[5:16]
    text = (f"A 股指数（{when}）：" + "、".join(f"{i['name']} {S(i['change'], 2)}" for i in idx) + "。"
            + (f"{'小盘股' if gap > 0 else '大盘股'}更强，中证1000 比沪深300 {'多涨' if gap > 0 else '少涨'} {abs(gap):.2f} 个百分点。" if gap is not None and abs(gap) >= 0.05 else ""))
    return ToolResult(True, text, {"type": "market", "time": when, "indices": idx, "small_minus_large": gap / 100 if gap is not None else None})


@tool("us_overnight", "查最近一个美股交易日的收盘：纳斯达克、标普500、费城半导体指数，以及英伟达、AMD、美光。聊外围、隔夜美股、科技股情绪的时候用。", {}, [])
def us_overnight(ctx: ToolContext) -> ToolResult:
    _, client = _mcp()
    data = client.call("get_overseas_market_close_snapshot", {"asOf": _now_cn().isoformat(timespec="seconds")}, ttl=1800)
    pick = lambda rows: [{"name": r["name"].replace("指数", ""), "close": r.get("close"), "change": r["changeRatio"] / 100}  # noqa: E731
                         for r in rows or [] if r.get("changeRatio") is not None]
    idx, chips = pick(data.get("indices")), pick(data.get("semiconductorBellwethers"))
    if not idx:
        return ToolResult(False, "最近一个美股交易日的收盘数据还没有。")
    day = str(data.get("sessionDate") or "")
    text = (f"美股最近一个交易日（{day[5:]}）收盘：" + "、".join(f"{i['name']} {S(i['change'], 2)}" for i in idx)
            + ("；" + "、".join(f"{i['name']} {S(i['change'], 2)}" for i in chips) if chips else "") + "。")
    return ToolResult(True, text, {"type": "overseas", "date": day, "indices": idx, "stocks": chips})


@tool("market_mood", "查最近一个收盘日的市场情绪复盘：赚钱效应和亏钱效应各在过去一年的什么位置、今天算亢奋/分歧/退潮/冰点/冷清/平常里的哪种，涨停跌停炸板、连板高度和龙头是谁，"
      "涨停集中在哪些题材和行业、是普涨还是分化，量能、融资、期货贴水、隔夜 VIX、大小票谁强。聊短线情绪、题材主线、打板接力、市场冷热、风险偏好的时候用。只是复盘，不是信号。", {}, [])
def market_mood(ctx: ToolContext) -> ToolResult:
    from ..analysis import mood

    d = mood.today(ctx.store)
    f, lad, th = d["facts"], d["ladder"], d["themes"] or {}
    top = [s["name"] for s in lad["stocks"] if s["streak"] == lad["height"]]
    parts = [f"{d['date']} 收盘后的情绪复盘：{d['summary']}"]
    if d["earn"] is not None and d["lose"] is not None:
        parts.append(f"赚钱效应在过去一年里排在 {d['earn']:.0f}/100，亏钱效应 {d['lose']:.0f}/100。")
    parts.append(f"涨停 {f['zt']} 只、跌停 {f['dt']} 只，炸板率 {P(f['bomb'])}；昨天涨停的票今天平均 {S(f['relay'])}，晋级率 {P(f['promo'])}，大面率 {P(f['burn'])}。")
    if top:
        parts.append(f"最高 {lad['height']} 连板（{'、'.join(top[:3])}），两板以上的共 {sum(lad['levels'].values())} 只。")
    if th.get("concepts"):
        parts.append("涨停扎堆的题材：" + "；".join(f"{c['name']} {c['zt']} 只" + (f"，连着 {c['days']} 天" if c["days"] >= 2 else "")
                                         + (f"，题材指数近 20 个交易日 {S(c['pct20'])}" if c.get("pct20") is not None else "") for c in th["concepts"]) + "。")
    if th.get("industries"):
        parts.append("涨停最多的行业：" + "、".join(f"{i['name']} {i['zt']} 只" for i in th["industries"][:3]) + f"；行业上{mood.breadth_text(th.get('breadth'))}。")
    if hot := d.get("heat"):
        parts.append(f"{'前一个交易日' if hot['late'] else '当天'}人气最高的票：" + "、".join(s["name"] for s in hot["stocks"][:5]) + f"。{hot['lesson']}。")
    parts += [f"{a['label']}：{a['say']}（{a['detail']}）。" for a in d["angles"]]
    if d.get("money"):
        parts.append(f"钱多不多（一年半载才变的慢变量）：{d.get('money_word') or ''}。" + "".join(f"{a['label']}：{a['say']}（{a['detail']}）。" for a in d["money"]))
    aft = d["after"]
    if aft["n"] >= 20 and aft["burn"] is not None:
        parts.append(f"过去三年这种状态出现过 {aft['n']} 天，第二天的大面率平均 {P(aft['burn'])}，平时是 {P(aft['base_burn'])}：差别不大的话就别当信号。")
    card = {"type": "mood", **{k: d[k] for k in ("date", "state", "state_name", "summary", "earn", "lose", "facts")}, "height": lad["height"], "leaders": top[:3],
            "concepts": [{"name": c["name"], "zt": c["zt"], "days": c["days"]} for c in th.get("concepts") or []]}
    return ToolResult(True, "".join(parts), card)


@tool("market_breadth", "查最近一个收盘日全市场的涨跌家数：多少只涨、多少只跌、多少只涨停跌停、涨幅居中的那只涨了多少。聊赚钱效应、市场冷热的时候用。", {}, [])
def market_breadth(ctx: ToolContext) -> ToolResult:
    snap, cur = ctx.store._current()
    import pandas as pd

    from ..analysis import mood
    df = cur.execute("""SELECT d.code, d.name, d.date, d.high, d.close, d.prev_close, d.amount, s.first_date, d.close / d.prev_close - 1 AS pct
                        FROM daily d JOIN securities s ON s.code = d.code
                        WHERE CAST(d.date AS VARCHAR) = ? AND d.prev_close > 0 AND d.volume > 0 AND d.code NOT LIKE 'bj%'""", [snap.data_end]).df()
    if df.empty:
        return ToolResult(False, "最近一个收盘日的行情还没有。")
    # 涨停、跌停和“今天的情绪”用同一个认法：不含 ST 和上市不满一个半月的新股，按涨停价认
    df["date"] = pd.to_datetime(df["date"]); df["first_date"] = pd.to_datetime(df["first_date"])
    flag = mood.prepare(df.assign(sector=None))
    up_lim, down_lim = int((flag.zt & flag.ok).sum()), int((flag.fall & flag.ok).sum())
    up, down, n = int((df.pct > 0).sum()), int((df.pct < 0).sum()), int(len(df))
    med = float(df.pct.median())
    text = (f"{snap.data_end} 全市场 {n} 只股票（不含北交所）：{up} 只上涨、{down} 只下跌，涨停 {up_lim} 只、跌停 {down_lim} 只（不算 ST 和新股），涨幅居中的那只是 {S(med)}。"
            + ("上涨的不到三成，亏钱效应明显。" if up / n < 0.3 else "上涨的超过七成，赚钱效应明显。" if up / n > 0.7 else ""))
    return ToolResult(True, text, {"type": "breadth", "date": snap.data_end, "n": n, "up": up, "down": down, "limit_up": up_lim, "limit_down": down_lim, "median": med})
