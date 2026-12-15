"""香草报价分析（券商场外期权报价）：入库、找异常、统计、给问期权用。登录用户能看；上传和管理只有管理员能做（见 api/routes/quotes.py）。"""
from __future__ import annotations

import datetime as dt
import logging
import threading
from collections import Counter

import numpy as np
import pandas as pd

from . import analysis as A
from .etf import EtfStore
from .feishu import FeishuError, fetch_sheet
from .parse import ETF_PREFIX as A_ETF
from .parse import QuoteFileError, date_from_name, parse_sheets, parse_workbook
from .store import QuoteStore

log = logging.getLogger(__name__)
TREND_DAYS = 60
CN_TZ = dt.timezone(dt.timedelta(hours=8))
# 每天自动去读的飞书报价表（公开链接，不用登录）。券商名就是入库时的券商名。
FEISHU_SOURCES = [
    {"broker": "国泰君安", "url": "https://gtjafxgl.feishu.cn/wiki/P8iNwNPLxiUbgakkyoJcYdCNn6d", "sheet": "香草报价"},
]
MIN_KEEP = 0.6          # 飞书取到的报价条数少于上一份的六成，当作取错了，不入库
NOTICE_DAYS = 30        # 个股展开：报价日之前看多少天的公告
UNLOCK_QUERY = "未来3个月限售解禁，解禁日期，解禁数量占流通股比例"      # 问财；自己写日期区间会被截断，只能这么问
UNLOCK_MIN = 1.0        # 解禁占流通股不到 1% 的不列
NOTICE_KEYS = ("业绩预告", "业绩快报", "年度报告", "半年度报告", "季度报告", "重大资产", "重组", "收购", "增持", "减持", "回购",
               "向特定对象发行", "非公开发行", "停牌", "复牌", "异常波动", "要约", "控制权")   # 算“重大公告”的标题关键词
EVENT_DAYS = 7          # 异动降档：报价日前几天内的重大公告
NEAR_NOTICES = 30       # “近月特别贵”的票最多给多少只自动查公告


def _now() -> str:
    return dt.datetime.now(CN_TZ).isoformat(timespec="seconds")


class QuoteService:
    def __init__(self, store: QuoteStore, market, etf: EtfStore | None = None, ifind=None):
        self.store, self.market, self.etf = store, market, etf
        self._ifind = ifind                  # 取 iFinD 客户端的函数（没配凭证时抛错）
        self._cache: dict[tuple, dict] = {}
        self._hit_cache: dict[tuple, dict] = {}
        self._level_cache: dict[tuple, list] = {}
        self._stale: dict[str, tuple[str, dict]] = {}     # 日期 → (算的时候的版本, 结果)：版本对不上时先给它，后台重算
        self._running: set[str] = set()                   # 正在后台重算的日期
        self._busy: dict[str, threading.Lock] = {}        # 同一天同时只算一份
        self.background = False                           # 服务真正跑起来以后才打开：有旧结果就先给旧的，后台重算（测试里关着，每次现算）
        self._lock = threading.Lock()
        self._jobs = threading.Lock()        # 飞书 / ETF 同一时间只跑一个
        self.status: dict[str, dict] = {}    # 最近一次飞书取数、ETF 同步的结果（管理页显示）
        self._notices: dict[tuple, list] = {}
        self._sector_cache: tuple[str, dict] | None = None
        self.auto_events = False             # 报价进来后自动去查解禁和公告（线上打开；本地和测试里手动点）

    # ---------------------------------------------------------- 飞书
    def fetch_feishu(self, source: dict | None = None, force: bool = False) -> dict:
        """读一张飞书报价表并入库。表没改过（版本号相同）就不重复入库。"""
        src = source or FEISHU_SOURCES[0]
        key = f"feishu:{src['broker']}"
        try:
            sheet = fetch_sheet(src["url"], src["sheet"])
            date = date_from_name(sheet.title)
            if not date:
                raise FeishuError(f"标题里看不出报价日期：{sheet.title}")
            mark = f"{sheet.title} · {src['sheet']} · 版本 {sheet.revision}"
            same = next((d for d in self.store.days() if d["date"] == date and d["broker"] == src["broker"]), None)
            if same and same["filename"] == mark and not force:
                out = {"ok": True, "date": date, "broker": src["broker"], "count": same["count"], "skipped": True, "message": "表没变，不用重取"}
            else:
                parsed = parse_sheets([(src["sheet"], sheet.rows)])
                rows = parsed["rows"]
                before = [d for d in self.store.days() if d["broker"] == src["broker"] and d["date"] < date]
                if before and len(rows) < MIN_KEEP * before[0]["count"]:
                    raise FeishuError(f"只读到 {len(rows)} 条报价，上一份（{before[0]['date']}）有 {before[0]['count']} 条，可能读错了，没入库")
                n = self.store.save(date, src["broker"], rows, "feishu", mark, "自动")
                self._after_ingest(date)
                out = {"ok": True, "date": date, "broker": src["broker"], "count": n, "codes": len({r["code"] for r in rows}),
                       "skipped": False, "message": f"读到 {n} 条报价"}
        except (FeishuError, QuoteFileError) as exc:
            out = {"ok": False, "broker": src["broker"], "message": str(exc)}
        except Exception as exc:  # noqa: BLE001  任何意外都不能让定时任务停掉
            log.exception("飞书取数出错")
            out = {"ok": False, "broker": src["broker"], "message": f"意外错误：{exc}"}
        self.status[key] = {**out, "at": _now(), "url": src["url"], "sheet": src["sheet"]}
        return self.status[key]

    def fetch_all_feishu(self, force: bool = False) -> list[dict]:
        for src in FEISHU_SOURCES:
            key = f"feishu:{src['broker']}"
            self.status[key] = {**(self.status.get(key) or {"broker": src["broker"], "url": src["url"], "sheet": src["sheet"]}),
                                "running": True, "message": "正在读", "at": _now()}
        with self._jobs:
            return [self.fetch_feishu(s, force) for s in FEISHU_SOURCES]

    # ---------------------------------------------------------- ETF 日线
    def etf_codes(self) -> list[str]:
        q = self.store.quotes()
        return sorted(q[q.kind == "etf"].code.unique()) if len(q) else []

    def sync_etf(self, end: dt.date | None = None) -> dict:
        from ..data.ifind_sync import default_end
        if self.etf is None:
            return {"ok": False, "message": "没有配置 ETF 存储"}
        self.status["etf"] = {**(self.status.get("etf") or {}), "running": True, "message": "正在同步（第一次要补全历史，十来分钟）", "at": _now()}
        with self._jobs:
            try:
                if self._ifind is None:
                    raise RuntimeError("没有配置 iFinD 凭证")
                client = self._ifind()
                codes = self.etf_codes()
                r = self.etf.sync(client, codes, end or default_end(), log=log.info)
                out = {"ok": True, **r, "etfs": len(codes),
                       "message": f"{len(codes)} 只 ETF：新补全历史 {r['new']} 只，更新 {r['updated']} 只，新增 {r['rows_added']} 行"
                                  + (f"；{len(r['missing'])} 只 iFinD 没数据" if r["missing"] else "")}
            except Exception as exc:  # noqa: BLE001
                log.exception("ETF 日线同步出错")
                out = {"ok": False, "message": str(exc)}
        self.status["etf"] = {**out, "at": _now(), **self.etf.status()}
        return self.status["etf"]

    def job_status(self) -> dict:
        return {"feishu": [self.status.get(f"feishu:{s['broker']}") or {"broker": s["broker"], "url": s["url"], "sheet": s["sheet"]}
                           for s in FEISHU_SOURCES],
                "etf": self.status.get("etf") or (self.etf.status() if self.etf else None),
                "events": self.status.get("events")}

    # ---------------------------------------------------------- 事件：解禁（问财）和“近月特别贵”那几只的公告
    def _after_ingest(self, date: str) -> None:
        if self.background:
            self.warm(date)
        if self.auto_events and self._ifind is not None:
            threading.Thread(target=self.sync_events, args=(date,), daemon=True).start()

    def sync_events(self, date: str | None = None) -> dict:
        """查这个报价日的解禁和公告并存下来（按报价日存，保留当时查到的）。"""
        from ..data.ifind import from_ths, to_ths
        from ..picks import wencai
        date = date or self._pick_date(None)
        self.status["events"] = {**(self.status.get("events") or {}), "running": True, "message": "正在查", "at": _now()}
        try:
            if not date:
                raise RuntimeError("还没有报价")
            if self._ifind is None:
                raise RuntimeError("没有配置 iFinD 凭证")
            client = self._ifind()
            t = wencai.ask(client, UNLOCK_QUERY)
            rows = []
            for code, day, ratio, kind in zip(t.get("股票代码") or [], t.get("解禁日期") or [], t.get("实际解禁比例") or [], t.get("解禁股类型") or []):
                try:
                    rows.append({"code": from_ths(code), "kind": "unlock", "event_date": str(day)[:10], "value": float(ratio), "text": kind})
                except (TypeError, ValueError):
                    continue
            self.store.save_events(date, rows, ("unlock",))
            res = self._analyze(date)
            near = [x["code"] for x in res["signals"] if x.get("kind") != "etf"]
            near += [a["code"] for a in res["anomalies"] if a["type"] == "near" and a.get("kind") != "etf"]
            near = list(dict.fromkeys(near))[:NEAR_NOTICES]
            start = (dt.date.fromisoformat(date) - dt.timedelta(days=NOTICE_DAYS)).isoformat()
            notes = []
            for code in near:
                try:
                    r = client.call("report_query", {"codes": to_ths(code), "functionpara": {"reportType": "901"}, "beginrDate": start, "endrDate": date,
                                                     "outputpara": "reportDate:Y,thscode:Y,secName:Y,reportTitle:Y,pdfURL:Y"})
                except Exception as exc:  # noqa: BLE001  -4001 是这段时间没有公告
                    if "-4001" not in str(exc):
                        log.warning("公告没取到 %s：%s", code, exc)
                    continue
                tb = (r.get("tables") or [{}])[0].get("table") or {}
                notes += [{"code": code, "kind": "notice", "event_date": str(d)[:10], "text": title, "url": url}
                          for d, title, url in zip(tb.get("reportDate") or [], tb.get("reportTitle") or [], tb.get("pdfURL") or [])]
            self.store.save_events(date, notes, ("notice",))
            out = {"ok": True, "date": date, "unlocks": len(rows), "notices": len(notes),
                   "message": f"{date}：未来 3 个月解禁 {len(rows)} 只；给 {len(near)} 只有异动或“近月特别贵”的票查了公告，共 {len(notes)} 条"}
        except Exception as exc:  # noqa: BLE001
            log.exception("查事件出错")
            out = {"ok": False, "message": str(exc)}
        self.status["events"] = {**out, "at": _now()}
        return self.status["events"]

    def _sectors(self) -> dict[str, str]:
        """code → 申万一级行业（个股行情库里的）。"""
        mid = self._market_id()
        if self._sector_cache and self._sector_cache[0] == mid:
            return self._sector_cache[1]
        try:
            _, cur = self.market._current()
            m = {c: s for c, s in cur.execute("SELECT code, sector_l1 FROM securities WHERE sector_l1 IS NOT NULL").fetchall()}
        except Exception:  # noqa: BLE001
            m = {}
        self._sector_cache = (mid, m)
        return m

    # ---------------------------------------------------------- 公告（个股展开时按需取，取过的记住）
    def notices(self, code: str, date: str) -> dict:
        if not code.startswith(("sh6", "sz0", "sz3", "bj")) or code.startswith(A_ETF):
            return {"items": [], "message": "ETF 没有公司公告"}
        key = (code, date)
        if key in self._notices:
            return {"items": self._notices[key]}
        if self._ifind is None:
            return {"items": [], "message": "没有配置 iFinD 凭证"}
        from ..data.ifind import to_ths
        start = (dt.date.fromisoformat(date) - dt.timedelta(days=NOTICE_DAYS)).isoformat()
        end = dt.datetime.now(CN_TZ).date().isoformat()
        try:
            r = self._ifind().call("report_query", {"codes": to_ths(code), "functionpara": {"reportType": "901"}, "beginrDate": start, "endrDate": end,
                                                    "outputpara": "reportDate:Y,thscode:Y,secName:Y,reportTitle:Y,pdfURL:Y"})
        except Exception as exc:  # noqa: BLE001
            if "-4001" in str(exc):          # 这段时间没有公告
                self._notices[key] = []
                return {"items": []}
            return {"items": [], "message": f"公告没取到：{exc}"}
        t = (r.get("tables") or [{}])[0].get("table") or {}
        items = [{"date": d, "title": title, "url": url} for d, title, url in
                 zip(t.get("reportDate") or [], t.get("reportTitle") or [], t.get("pdfURL") or [])]
        items.sort(key=lambda x: x["date"], reverse=True)
        self._notices[key] = items
        return {"items": items}

    # ---------------------------------------------------------- 入库
    def upload(self, data: bytes, filename: str, broker: str, date: str | None, by: str | None, source: str = "excel") -> dict:
        broker = (broker or "").strip()[:40]
        if not broker:
            raise ValueError("请填写券商名字")
        date = date or date_from_name(filename)
        if not date:
            raise ValueError("文件名里看不出报价日期，请手动选一下日期")
        dt.date.fromisoformat(date)
        parsed = parse_workbook(data)
        rows, caps = parsed["rows"], parsed.get("caps") or {}
        n = self.store.save(date, broker, rows, source, filename, by) if rows else 0
        if caps:                                   # 额度表：和报价分开存。只有额度的文件不动这家当天的报价
            self.store.save_caps(date, broker, caps)
        if rows:
            self._after_ingest(date)
        quoted = {r["code"] for r in rows}
        out = {"date": date, "broker": broker, "count": n, "codes": len(quoted), "sheets": parsed["sheets"],
               "unquoted": len(set(parsed["listed"]) - quoted)}
        if caps:
            out |= {"quota": len(caps), "quota_sheets": parsed.get("quota_sheets") or [], "quota_only": not rows,
                    "has_quotes": any(d["date"] == date and d["broker"] == broker for d in self.store.days())}
        return out

    # ---------------------------------------------------------- 日子
    def dates(self) -> list[str]:
        return sorted({d["date"] for d in self.store.days()}, reverse=True)

    def _pick_date(self, date: str | None) -> str | None:
        ds = self.dates()
        if not ds:
            return None
        if date and date in ds:
            return date
        if date:
            earlier = [d for d in ds if d <= date]
            return earlier[0] if earlier else None
        return ds[0]

    # ---------------------------------------------------------- 行情
    def _closes(self, codes: list[str], since: str) -> tuple[pd.DataFrame, str | None]:
        """个股从行情库取，ETF 从 ETF 日线取。返回 (code, date, close 复权后) 和个股行情的截止日。"""
        frames, data_end = [], None
        try:
            snap, cur = self.market._current()
            cur.register("quote_codes", pd.DataFrame({"code": codes}))
            frames.append(cur.execute("""SELECT d.code, CAST(d.date AS VARCHAR) AS date, d.close * d.adj_factor AS close, d.volume
                               FROM daily d JOIN quote_codes USING (code) WHERE d.date >= CAST(? AS DATE) ORDER BY d.code, d.date""", [since]).df())
            data_end = snap.manifest.get("data_end")
        except Exception:  # noqa: BLE001  没有行情版本时只做不依赖行情的那几种异常
            pass
        if self.etf is not None:
            frames.append(self.etf.closes(codes, since))
        frames = [f for f in frames if len(f)]
        if not frames:
            return pd.DataFrame(columns=["code", "date", "close", "volume"]), data_end
        return pd.concat(frames, ignore_index=True).sort_values(["code", "date"]).reset_index(drop=True), data_end

    # ---------------------------------------------------------- 一天的全貌
    def _frames(self, date: str):
        """这一天各家的报价，和每家它自己的上一份。"""
        days = self.store.days()
        brokers_today = [d for d in days if d["date"] == date]
        prev_dates = {}
        for d in brokers_today:
            earlier = [x["date"] for x in days if x["broker"] == d["broker"] and x["date"] < date]
            if earlier:
                prev_dates[d["broker"]] = max(earlier)
        q = A.mark_floor(self.store.quotes(sorted({date, *prev_dates.values()})))
        today = q[q.date == date]
        prev = {b: q[(q.date == d) & (q.broker == b)] for b, d in prev_dates.items()}
        return days, brokers_today, prev_dates, q, today, prev

    def _hits(self, date: str) -> dict:
        """某一天的期权费跳升（不含定级）。前几天的结果要反复用，按报价版本缓存。"""
        key = (date, self.store.stamp())
        with self._lock:
            if key in self._hit_cache:
                return self._hit_cache[key]
        *_, today, prev = self._frames(date)
        out = A.day_hits(today, prev)
        with self._lock:
            self._hit_cache = {k: v for k, v in self._hit_cache.items() if k[1] == key[1]} | {key: out}
        return out

    def _flags(self, date: str, hits: dict, closes: pd.DataFrame, rv: pd.DataFrame, unlock_by: dict, notice_by: dict, sector: list[dict]) -> dict[str, list[dict]]:
        """异动的票哪些要降档：波动本身在变、量价异常、事件窗口、所在行业这家整体涨价。"""
        codes = {h["code"] for h in hits["hits"]} | {q["code"] for q in hits["quota"]}
        out: dict[str, list[dict]] = {c: [] for c in codes}
        lo, hi = A.RV_STATE
        c = closes[closes.code.isin(codes) & (closes.date <= date)] if len(closes) else closes
        for code, g in c.groupby("code"):
            fl = out[code]
            if code in rv.index and 1 in rv.columns and 3 in rv.columns and pd.notna(rv.at[code, 1]) and pd.notna(rv.at[code, 3]) and rv.at[code, 3] > 0:
                x = float(rv.at[code, 1] / rv.at[code, 3])
                if not lo <= x <= hi:
                    fl.append({"key": "vol_state", "text": f"近 20 天的波动是近 60 天的 {x:.2f} 倍，波动本身在{'放大' if x > hi else '收缩'}"})
            if len(g) >= 2:
                ret = float(g.close.iloc[-1] / g.close.iloc[-2] - 1)
                parts = [f"最近一个交易日涨跌 {ret * 100:+.1f}%"] if abs(ret) > A.SPOT_RET else []
                if "volume" in g and len(g) >= 6:
                    avg = g.volume.iloc[-21:-1].mean()
                    if avg and g.volume.iloc[-1] > A.SPOT_VOL * avg:
                        parts.append(f"成交量是 20 日均量的 {g.volume.iloc[-1] / avg:.1f} 倍")
                if parts:
                    fl.append({"key": "spot", "text": "，".join(parts)})
        end1 = (dt.date.fromisoformat(date) + dt.timedelta(days=31)).isoformat()
        start = (dt.date.fromisoformat(date) - dt.timedelta(days=EVENT_DAYS)).isoformat()
        sectors = self._sectors()
        raised = {(b["broker"], x["sector"]) for b in sector for x in b["sectors"] if "raised" in x["flags"]}
        for code in codes:
            u = [e for e in unlock_by.get(code, []) if date < e["event_date"] <= end1 and (e["value"] or 0) >= UNLOCK_MIN]
            if u:
                out[code].append({"key": "event", "text": f"一个月内有解禁 {u[0]['value']:.1f}%（{u[0]['event_date'][5:]}）"})
            n = sorted((e for e in notice_by.get(code, []) if e["event_date"] >= start and any(k in (e["text"] or "") for k in NOTICE_KEYS)),
                       key=lambda e: e["event_date"], reverse=True)
            if n:
                out[code].append({"key": "event", "text": f"近 {EVENT_DAYS} 天有公告：{n[0]['text']}"})
            for h in hits["hits"]:
                if h["code"] == code and (h["broker"], sectors.get(code)) in raised:
                    out[code].append({"key": "sector", "text": f"{h['broker']} 当天给{sectors[code]}的很多票都涨了价"})
        return {k: v for k, v in out.items() if v}

    def _analyze(self, date: str) -> dict:
        """这一天的分析结果。算一次要几十秒，所以：内存里有就用；库里存的版本对得上也直接用；
        对不上（有人刚传了新报价、行情刚同步）时先给上次的结果并标 refreshing，后台重算；从没算过才当场算。"""
        key = (date, self.store.stamp(), self._market_id())
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            old = self._stale.get(date)
        if old is None:
            old = self.store.load_result(date)
            if old:
                with self._lock:
                    self._stale[date] = old
        if old and old[0] == "|".join(key):
            with self._lock:
                self._cache = {k: v for k, v in self._cache.items() if k[1:] == key[1:]} | {key: old[1]}
            return old[1]
        if old and self.background:
            self._refresh(date)
            return {**old[1], "refreshing": True}
        return self._compute_once(date)

    def _compute_once(self, date: str) -> dict:
        lock = self._busy.setdefault(date, threading.Lock())
        with lock:                                         # 两个请求同时来：第二个等第一个算完直接拿
            key = (date, self.store.stamp(), self._market_id())
            with self._lock:
                if key in self._cache:
                    return self._cache[key]
            out = self._compute(date, key)
            try:
                self.store.save_result(date, "|".join(key), out)
            except Exception:  # noqa: BLE001  存不上不影响这次返回
                log.exception("报价分析结果没存上 %s", date)
            with self._lock:
                self._stale[date] = ("|".join(key), out)
            return out

    def _refresh(self, date: str) -> None:
        with self._lock:
            if date in self._running:
                return
            self._running.add(date)

        def run():
            try:
                self._compute_once(date)
            except Exception:  # noqa: BLE001
                log.exception("后台重算报价分析出错 %s", date)
            finally:
                with self._lock:
                    self._running.discard(date)
        threading.Thread(target=run, daemon=True, name=f"quotes-{date}").start()

    def warm(self, date: str | None = None) -> None:
        """后台把这一天（不给就是最新一天）算好：服务启动时、报价进来后、行情同步后调。已经是最新的不会重算。"""
        d = date or self._pick_date(None)
        if not d:
            return
        key = "|".join((d, self.store.stamp(), self._market_id()))
        old = self._stale.get(d) or self.store.load_result(d)
        if not old or old[0] != key:
            self._refresh(d)

    def warm_all(self) -> None:
        """服务启动时：先把最新一天算好，再把从没算过的日子一天天补上（算过的等有人看时再后台更新）。"""
        try:
            latest = self._pick_date(None)
            if not latest:
                return
            key = "|".join((latest, self.store.stamp(), self._market_id()))
            old = self.store.load_result(latest)
            if not old or old[0] != key:
                self._compute_once(latest)
            for d in sorted(self.dates(), reverse=True):
                if d != latest and not self.store.load_result(d):
                    self._compute_once(d)
        except Exception:  # noqa: BLE001
            log.exception("预先计算报价分析出错")

    def _level(self, days: list[dict], date: str) -> list[dict]:
        """整体贵贱走势：每个报价日每家券商个股平值期权费的中位数。一天的结果只跟那天的报价有关，算过就记住。"""
        out = []
        for d in sorted({x["date"] for x in days if x["date"] <= date})[-TREND_DAYS:]:
            k = (d, tuple(sorted((x["broker"], x["uploaded_at"]) for x in days if x["date"] == d)))
            with self._lock:
                got = self._level_cache.get(k)
            if got is None:
                got = A.level_trend(self.store.atm_fees([d]))
                with self._lock:
                    self._level_cache = {a: b for a, b in self._level_cache.items() if a[0] != d} | {k: got}
            out += got
        return out

    def _compute(self, date: str, key: tuple) -> dict:
        days, brokers_today, prev_dates, q, today, prev = self._frames(date)

        codes = sorted(today.code.unique())
        start = (dt.date.fromisoformat(date) - dt.timedelta(days=400)).isoformat()
        closes, data_end = self._closes(sorted(set(q.code)), start)       # 含上一份里有、这份停报的票
        rv = A.realized_vols(closes, date)
        rv_asof = closes[closes.date <= date].date.max() if len(closes) else None
        anomalies = A.detect(today, prev, rv)
        etf_names = self._etf_names()
        for x in anomalies:
            x["name"] = x["name"] or etf_names.get(x["code"])
        # 回看：报价日（行情里最近的那天）收盘到现在最新收盘，这只票涨了多少
        since = _since(closes, date)
        for a in anomalies:
            s = since.get(a["code"])
            a["since"] = s
        bp = A.best_price(today, rv)
        # 券商对比、行业汇总
        compare = A.broker_compare(today)
        odd_by = Counter(a.get("broker") for a in anomalies if a["type"] == "odd")
        for c in compare:
            c["odd"] = int(odd_by.get(c["broker"], 0))
        sector = A.sector_moves(today, prev, self._sectors())
        # 事件：一个月内的解禁；“近月特别贵”的票挂上解禁和公告
        events = self.store.events(date)
        synced = bool(events)
        end1 = (dt.date.fromisoformat(date) + dt.timedelta(days=31)).isoformat()
        unlock_by: dict[str, list] = {}
        notice_by: dict[str, list] = {}
        for e in events:
            (unlock_by if e["kind"] == "unlock" else notice_by).setdefault(e["code"], []).append(e)
        # 期权费异动：今天的跳升 + 前几个报价日有没有出现过 → 三档；再按波动、量价、事件降档
        hits = A.day_hits(today, prev)
        earlier = sorted({d["date"] for d in days if d["date"] < date}, reverse=True)[:A.SIG_DAYS - 1]
        past = [A.day_peaks(self._hits(d)) for d in earlier]
        signals = A.grade(hits, past, self._flags(date, hits, closes, rv, unlock_by, notice_by, sector))
        all_names = today.drop_duplicates("code").set_index("code")[["name", "kind"]].to_dict("index")
        for x in signals:
            n = all_names.get(x["code"]) or {}
            x["name"], x["kind"] = n.get("name") or etf_names.get(x["code"]), n.get("kind")
            x["since"] = since.get(x["code"])
        moves = {m["broker"]: m for m in hits["brokers"]}
        for a in anomalies:
            if a["type"] != "near":
                continue
            u = [e for e in unlock_by.get(a["code"], []) if date < e["event_date"] <= end1]
            n = sorted(notice_by.get(a["code"], []), key=lambda e: e["event_date"], reverse=True)
            a["events"] = {"unlocks": u, "notices": n[:3], "synced": synced}
            if synced:
                a["text"] += "。" + (f"一个月内有解禁 {u[0]['value']:.1f}%（{u[0]['event_date'][5:]}）" if u else "一个月内没查到解禁")
                a["text"] += f"；近 30 天 {len(n)} 条公告，最近：{n[0]['text']}" if n else "；近 30 天没有公告"
        nm = A.near_month(today)
        near_r = nm.groupby("code").r.max().to_dict() if len(nm) else {}
        ratio3 = bp[bp.tenor == 3].set_index("code").ratio.to_dict() if len(bp) else {}
        names = {**etf_names, **today.dropna(subset=["name"]).drop_duplicates("code").set_index("code").name.to_dict()}
        quoted = set(codes)
        unlocks = [{"code": c, "name": names.get(c), "event_date": e["event_date"], "value": e["value"], "text": e["text"],
                    "near": _r(near_r.get(c)), "ratio": _r(ratio3.get(c))}
                   for c, es in unlock_by.items() if c in quoted
                   for e in es if date < e["event_date"] <= end1 and (e["value"] or 0) >= UNLOCK_MIN]
        unlocks.sort(key=lambda x: -(x["value"] or 0))
        level = self._level(days, date)
        stock_ratio = bp[(bp.kind == "stock") & (bp.tenor == 3)].ratio.dropna()
        out = {
            "date": date,
            "brokers": [{"broker": d["broker"], "source": d["source"], "count": d["count"], "uploaded_at": d["uploaded_at"],
                         "uploaded_by": d["uploaded_by"], "codes": int(today[today.broker == d["broker"]].code.nunique()),
                         "prev_date": prev_dates.get(d["broker"]),
                         "quota": bool(today[today.broker == d["broker"]].quota.notna().any()),
                         "quota_prev": bool(d["broker"] in prev and prev[d["broker"]].quota.notna().any()),
                         "unchanged": bool((moves.get(d["broker"]) or {}).get("unchanged")),
                         "systemic": bool((moves.get(d["broker"]) or {}).get("systemic")),
                         "base": (moves.get(d["broker"]) or {}).get("base")} for d in brokers_today],
            "codes": len(codes),
            "stocks": int(today[today.kind == "stock"].code.nunique()),
            "etfs": int(today[today.kind == "etf"].code.nunique()),
            "floor_rows": int(today.floor.sum()),
            "signals": signals,
            "signal_counts": {k: sum(x["level"] == k for x in signals) for k in A.LEVELS},
            "levels": A.LEVELS,
            "anomalies": anomalies,
            "counts": dict(Counter(a["type"] for a in anomalies)),
            "stats": {"ratio_hist": A.ratio_hist(bp[bp.kind == "stock"]), "median_ratio": _r(stock_ratio.median()) if len(stock_ratio) else None,
                      "level": level, "since_by_type": _since_by_type(anomalies), "since_by_level": _since_by_level(signals),
                      "near_base": _r(nm.r.median()) if len(nm) else None},
            "compare": compare, "sectors": sector,
            "unlocks": unlocks[:40], "events_synced": synced,
            "rv_asof": rv_asof, "data_end": data_end,
            "params": A.PARAMS, "types": A.TYPES,
        }
        out = _clean(out)
        with self._lock:
            self._cache = {k: v for k, v in self._cache.items() if k[1:] == key[1:]} | {key: out}
        return out

    def _market_id(self) -> str:
        try:
            mid = self.market.snapshot().version_id
        except Exception:  # noqa: BLE001
            mid = ""
        if self.etf is not None and self.etf.path.exists():
            mid += f"|etf{self.etf.path.stat().st_mtime}"
        return mid

    def _etf_names(self) -> dict[str, str]:
        if self.etf is None:
            return {}
        df = self.etf.frame()
        return df.groupby("code").name.last().dropna().to_dict() if len(df) else {}

    def day(self, date: str | None = None) -> dict:
        d = self._pick_date(date)
        if not d:
            return {"date": None, "dates": [], "brokers": [], "anomalies": [], "counts": {}, "marks": [], "types": A.TYPES, "params": A.PARAMS,
                    "signals": [], "signal_counts": {k: 0 for k in A.LEVELS}, "levels": A.LEVELS,
                    "compare": [], "sectors": [], "unlocks": [], "events_synced": False}
        out = dict(self._analyze(d))
        out["dates"] = self.dates()
        out["marks"] = self.store.marks(date=d)
        return out

    def card(self) -> dict:
        """选股页上那张卡：最近一天报价进来了几家、多少只、多少只异常，挑几只最显眼的。"""
        d = self._pick_date(None)
        if not d:
            return {"date": None, "brokers": 0, "codes": 0, "flagged": 0, "signals": {k: 0 for k in A.LEVELS}, "counts": {}, "stars": [], "marked": 0}
        a = self._analyze(d)
        stars = [{"code": x["code"], "name": x["name"] or x["code"], "label": x["label"], "type": x["level"], "value": x["value"]}
                 for x in a["signals"] if not x["weak"]][:5]
        alerts = [f"{b['broker']} 今天整体涨价，不逐只定级" for b in a["brokers"] if b.get("systemic")]
        alerts += [f"{b['broker']} 这份和上一份一样，可能还没更新" for b in a["brokers"] if b.get("unchanged")]
        for b in a["sectors"]:
            for sec in b["sectors"]:
                if "dropped" in sec["flags"]:
                    alerts.append(f"{b['broker']} 撤了{sec['sector']} {sec['dropped_rate'] * 100:.0f}% 的报价")
                elif "raised" in sec["flags"]:
                    alerts.append(f"{b['broker']} 给{sec['sector']} {sec['raised_rate'] * 100:.0f}% 的票涨了价")
        return {"date": d, "refreshing": bool(a.get("refreshing")),
                "brokers": len(a["brokers"]), "codes": a["codes"], "flagged": len(a["signals"]), "signals": a["signal_counts"],
                "counts": a["counts"], "stars": stars, "marked": len({m["code"] for m in self.store.marks(date=d)}),
                "median_ratio": a["stats"]["median_ratio"], "sector_alerts": alerts[:3]}

    # ---------------------------------------------------------- 一只票
    def stock(self, code: str, date: str | None = None) -> dict:
        d = self._pick_date(date)
        hist = A.mark_floor(self.store.quotes(code=code)) if d else pd.DataFrame()
        if not d or hist.empty:
            return {"code": code, "date": d, "quotes": [], "history": [], "vols": [], "signals": [], "anomalies": [], "marks": self.store.marks(code=code)}
        # mark_floor 要和全表比才知道是不是保底价：用当天全表算
        full = A.mark_floor(self.store.quotes([d]))
        today = full[full.code == code]
        closes, _ = self._closes([code], (dt.date.fromisoformat(d) - dt.timedelta(days=400)).isoformat())
        rv = A.realized_vols(closes, d)
        bp = A.best_price(today, rv) if len(today) else pd.DataFrame()
        atm = today[(today.strike == A.ATM) & ~today.floor].sort_values("fee")

        def second(t):                     # 第二便宜的那家（按原始报价）
            x = atm[atm.tenor == t]
            return (x.broker.iloc[1], float(x.fee.iloc[1])) if len(x) >= 2 else (None, None)
        vols = [{"tenor": int(t), "rv": _r(rv.at[code, t]) if code in rv.index else None,
                 "best_fee": _r(b.fee.iloc[0]) if len(b := bp[bp.tenor == t]) else None,
                 "best_broker": b.broker.iloc[0] if len(b) else None,
                 "next_broker": second(t)[0], "next_fee": _r(second(t)[1]),
                 "iv": _r(b.iv.iloc[0]) if len(b) else None, "ratio": _r(b.ratio.iloc[0]) if len(b) else None}
                for t in sorted(today.tenor.unique())]
        hist = hist[(hist.strike == A.ATM) & (hist.date <= d)]
        history = [{"date": r.date, "broker": r.broker, "tenor": int(r.tenor), "fee": float(r.fee)} for r in hist.sort_values("date").itertuples()]
        a = self._analyze(d)
        name = today.name.dropna().iloc[0] if today.name.notna().any() else self._etf_names().get(code)
        return _clean({
            "code": code, "name": name, "kind": today.kind.iloc[0] if len(today) else None, "date": d,
            "quotes": [{"broker": r.broker, "strike": int(r.strike), "tenor": int(r.tenor), "fee": float(r.fee), "floor": bool(r.floor),
                        "cap": None if pd.isna(r.cap) else float(r.cap), "quota": None if pd.isna(r.quota) else float(r.quota)} for r in today.sort_values(["broker", "strike", "tenor"]).itertuples()],
            "vols": vols, "history": history,
            "signals": [x for x in a["signals"] if x["code"] == code],
            "anomalies": [x for x in a["anomalies"] if x["code"] == code],
            "marks": self.store.marks(code=code),
            "unlocks": [e for e in self.store.events(d, code) if e["kind"] == "unlock" and e["event_date"] > d],
        })

    def for_ask(self, code: str) -> dict | None:
        """问期权用：这只票在每家券商最近一份报价里的平值报价（期限换成交易日）。"""
        latest: dict[str, str] = {}
        for d in self.store.days():
            latest[d["broker"]] = max(latest.get(d["broker"], ""), d["date"])
        if not latest:
            return None
        q = A.mark_floor(self.store.quotes(sorted(set(latest.values()))))
        q = q[[latest.get(b) == d for b, d in zip(q.broker, q.date)]]
        t = q[(q.code == code) & (q.strike == A.ATM)]
        if t.empty:
            return None
        return {"date": max(t.date), "items": [{"broker": r.broker, "date": r.date, "tenor": int(r.tenor), "horizon": min(250, int(r.tenor) * 21),
                                                "fee": float(r.fee), "floor": bool(r.floor)} for r in t.sort_values(["tenor", "fee"]).itertuples()]}


def _since(closes: pd.DataFrame, date: str) -> dict[str, dict]:
    if closes.empty:
        return {}
    out = {}
    for code, g in closes.groupby("code"):
        before = g[g.date <= date]
        if before.empty or len(g) == len(before):
            continue
        c0 = before.close.iloc[-1]
        out[code] = {"from": before.date.iloc[-1], "to": g.date.iloc[-1], "days": int(len(g) - len(before)),
                     "ret": float(g.close.iloc[-1] / c0 - 1)}
    return out


def _since_by_type(anomalies: list[dict]) -> list[dict]:
    """每种异常：报价日之后到现在，这些票平均涨了多少（有行情的才算）。"""
    out = []
    for typ, label in A.TYPES.items():
        r = [a["since"]["ret"] for a in anomalies if a["type"] == typ and a.get("since")]
        if r:
            out.append({"type": typ, "label": label, "n": len(r), "mean": float(np.mean(r)), "up": float(np.mean([x > 0 for x in r]))})
    return out


def _since_by_level(signals: list[dict]) -> list[dict]:
    """三档各自：报价日之后到现在，这些票平均涨了多少。用来验证“期权费异动”有没有用。"""
    out = []
    for level, label in A.LEVELS.items():
        r = [x["since"]["ret"] for x in signals if x["level"] == level and x.get("since")]
        if r:
            out.append({"level": level, "label": label, "n": len(r), "mean": float(np.mean(r)), "up": float(np.mean([v > 0 for v in r]))})
    return out


def _r(v):
    if v is None:
        return None
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(f) else round(f, 6)


def _clean(v):
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_clean(x) for x in v]
    if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
        return None
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        return _clean(v.item())
    return v
