"""报价和人工标记的存取。"""
from __future__ import annotations

import datetime as dt
import gzip
import json

import pandas as pd
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import Engine

from ..auth.db import option_quotes, quote_caps, quote_days, quote_events, quote_marks, quote_results

MARK_TAGS = ("关注", "能做", "不碰")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


def _plain(v):
    """numpy 的数字转成普通数字再存。"""
    return v.item() if hasattr(v, "item") else str(v)


class QuoteStore:
    def __init__(self, engine: Engine):
        self.engine = engine

    # ---------------------------------------------------------- 报价
    def save(self, date: str, broker: str, rows: list[dict], source: str, filename: str | None = None, by: str | None = None) -> int:
        """一家券商一天的报价整份覆盖（同一天重传一次，以新的为准）。"""
        with self.engine.begin() as conn:
            conn.execute(delete(option_quotes).where(option_quotes.c.date == date, option_quotes.c.broker == broker))
            conn.execute(delete(quote_days).where(quote_days.c.date == date, quote_days.c.broker == broker))
            conn.execute(insert(quote_days).values(date=date, broker=broker, source=source, filename=(filename or "")[:200],
                                                   count=len(rows), uploaded_at=_now(), uploaded_by=by))
            if rows:
                conn.execute(insert(option_quotes), [{"date": date, "broker": broker, "code": r["code"], "name": r.get("name"),
                                                      "kind": r["kind"], "strike": r["strike"], "tenor": r["tenor"],
                                                      "fee": r["fee"], "cap": r.get("cap")} for r in rows])
        return len(rows)

    # ---------------------------------------------------------- 算好的结果
    def load_result(self, date: str) -> tuple[str, dict] | None:
        """这个报价日上次算好的结果：(当时的版本, 结果)。没算过返回 None。"""
        with self.engine.connect() as conn:
            r = conn.execute(select(quote_results.c.key, quote_results.c.body).where(quote_results.c.date == date)).first()
        return (r.key, json.loads(gzip.decompress(r.body))) if r else None

    def save_result(self, date: str, key: str, data: dict) -> None:
        body = gzip.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":"), default=_plain).encode("utf-8"), 5)
        with self.engine.begin() as conn:
            conn.execute(delete(quote_results).where(quote_results.c.date == date))
            conn.execute(insert(quote_results).values(date=date, key=key[:600], body=body, created_at=_now()))

    def atm_fees(self, dates: list[str]) -> pd.DataFrame:
        """只取个股平值 1 / 3 个月的报价（算“整体贵贱走势”用，比整份读快得多）。"""
        q = select(option_quotes.c.date, option_quotes.c.broker, option_quotes.c.kind, option_quotes.c.strike, option_quotes.c.tenor,
                   option_quotes.c.fee).where(option_quotes.c.date.in_(dates), option_quotes.c.strike == 100, option_quotes.c.kind == "stock",
                                              option_quotes.c.tenor.in_([1, 3]))
        with self.engine.connect() as conn:
            rows = conn.execute(q).all()
        return pd.DataFrame([tuple(r) for r in rows], columns=["date", "broker", "kind", "strike", "tenor", "fee"])

    def save_caps(self, date: str, broker: str, caps: dict[str, float]) -> int:
        """一家券商一天的额度表整份覆盖。"""
        with self.engine.begin() as conn:
            conn.execute(delete(quote_caps).where(quote_caps.c.date == date, quote_caps.c.broker == broker))
            if caps:
                at = _now()
                conn.execute(insert(quote_caps), [{"date": date, "broker": broker, "code": c, "cap": float(v), "created_at": at} for c, v in caps.items()])
        return len(caps)

    def cap_days(self) -> set[tuple[str, str]]:
        """哪些（日期, 券商）传过额度表。"""
        with self.engine.connect() as conn:
            return {(r.date, r.broker) for r in conn.execute(select(quote_caps.c.date, quote_caps.c.broker).distinct())}

    def remove(self, date: str, broker: str) -> bool:
        with self.engine.begin() as conn:
            if not conn.execute(select(func.count()).select_from(quote_days).where(quote_days.c.date == date, quote_days.c.broker != broker)).scalar():
                conn.execute(delete(quote_results).where(quote_results.c.date == date))     # 这天最后一家也删了：结果不留
            conn.execute(delete(quote_caps).where(quote_caps.c.date == date, quote_caps.c.broker == broker))
            conn.execute(delete(option_quotes).where(option_quotes.c.date == date, option_quotes.c.broker == broker))
            return conn.execute(delete(quote_days).where(quote_days.c.date == date, quote_days.c.broker == broker)).rowcount > 0

    def days(self) -> list[dict]:
        """进过报价的日子：[{date, broker, source, filename, count, uploaded_at, uploaded_by}]，新的在前。"""
        with self.engine.connect() as conn:
            rows = conn.execute(select(quote_days).order_by(quote_days.c.date.desc(), quote_days.c.broker)).all()
        return [{**r._mapping, "uploaded_at": r.uploaded_at.isoformat(timespec="seconds") + "Z"} for r in rows]

    def stamp(self) -> str:
        d = self.days()
        with self.engine.connect() as conn:
            ev = conn.execute(select(func.count(), func.max(quote_events.c.created_at))).first()
            cp = conn.execute(select(func.count(), func.max(quote_caps.c.created_at))).first()
        return f"{cp[0]}:{cp[1]}:" + f"{len(d)}:{max((x['uploaded_at'] for x in d), default='')}:{'|'.join(sorted(x['broker'] for x in d))[:200]}:{ev[0]}:{ev[1]}"

    def rename(self, old: str, new: str) -> int:
        """改券商名：这家所有日子的报价一起改。新名字已经有同一天的报价时不改（会撞在一起）。返回改了几份。"""
        with self.engine.begin() as conn:
            mine = {r.date for r in conn.execute(select(quote_days.c.date).where(quote_days.c.broker == old))}
            theirs = {r.date for r in conn.execute(select(quote_days.c.date).where(quote_days.c.broker == new))}
            if not mine:
                raise KeyError(old)
            if mine & theirs:
                raise ValueError(f"“{new}”在 {'、'.join(sorted(mine & theirs))} 已经有报价了，不能合并")
            conn.execute(update(option_quotes).where(option_quotes.c.broker == old).values(broker=new))
            conn.execute(update(quote_days).where(quote_days.c.broker == old).values(broker=new))
            conn.execute(update(quote_caps).where(quote_caps.c.broker == old).values(broker=new))
        return len(mine)

    # ---------------------------------------------------------- 事件（解禁、公告）
    def save_events(self, date: str, rows: list[dict], kinds: tuple[str, ...]) -> None:
        """这个报价日、这几类事件整份替换。"""
        with self.engine.begin() as conn:
            conn.execute(delete(quote_events).where(quote_events.c.date == date, quote_events.c.kind.in_(kinds)))
            if rows:
                conn.execute(insert(quote_events), [{"date": date, "code": r["code"], "kind": r["kind"], "event_date": r["event_date"],
                                                     "value": r.get("value"), "text": (r.get("text") or "")[:500], "url": (r.get("url") or "")[:300] or None,
                                                     "created_at": _now()} for r in rows])

    def events(self, date: str, code: str | None = None) -> list[dict]:
        q = select(quote_events).where(quote_events.c.date == date)
        if code:
            q = q.where(quote_events.c.code == code)
        with self.engine.connect() as conn:
            rows = conn.execute(q.order_by(quote_events.c.event_date)).all()
        return [{"code": r.code, "kind": r.kind, "event_date": r.event_date, "value": r.value, "text": r.text, "url": r.url} for r in rows]

    def quotes(self, dates: list[str] | None = None, code: str | None = None, broker: str | None = None) -> pd.DataFrame:
        q = select(option_quotes.c.date, option_quotes.c.broker, option_quotes.c.code, option_quotes.c.name, option_quotes.c.kind,
                   option_quotes.c.strike, option_quotes.c.tenor, option_quotes.c.fee, option_quotes.c.cap)
        if dates is not None:
            q = q.where(option_quotes.c.date.in_(dates))
        if code:
            q = q.where(option_quotes.c.code == code)
        if broker:
            q = q.where(option_quotes.c.broker == broker)
        c = select(quote_caps.c.date, quote_caps.c.broker, quote_caps.c.code, quote_caps.c.cap)
        if dates is not None:
            c = c.where(quote_caps.c.date.in_(dates))
        if broker:
            c = c.where(quote_caps.c.broker == broker)
        if code:
            c = c.where(quote_caps.c.code == code)
        with self.engine.connect() as conn:
            rows = conn.execute(q).all()
            caps = conn.execute(c).all()
        has = self.cap_days()
        df = pd.DataFrame([tuple(r) for r in rows], columns=["date", "broker", "code", "name", "kind", "strike", "tenor", "fee", "cap"])
        # quota：额度表里的额度（万元）。这家这天传过额度表、但这只票不在表里 → 0（没有额度）；没传过额度表 → 空
        by = {(r.date, r.broker, r.code): r.cap for r in caps}
        df["quota"] = [by.get((d, b, k), 0.0) if (d, b) in has else None for d, b, k in zip(df.date, df.broker, df.code)]
        df["quota"] = df.quota.astype(float)
        return df

    # ---------------------------------------------------------- 标记
    def mark(self, date: str, code: str, user_id: int, username: str, tag: str, note: str | None) -> None:
        with self.engine.begin() as conn:
            done = conn.execute(update(quote_marks).where(quote_marks.c.date == date, quote_marks.c.code == code, quote_marks.c.user_id == user_id)
                                .values(tag=tag, note=note, username=username, created_at=_now())).rowcount
            if not done:
                conn.execute(insert(quote_marks).values(date=date, code=code, user_id=user_id, username=username, tag=tag, note=note, created_at=_now()))

    def unmark(self, date: str, code: str, user_id: int) -> bool:
        with self.engine.begin() as conn:
            return conn.execute(delete(quote_marks).where(quote_marks.c.date == date, quote_marks.c.code == code,
                                                         quote_marks.c.user_id == user_id)).rowcount > 0

    def marks(self, date: str | None = None, code: str | None = None) -> list[dict]:
        q = select(quote_marks)
        if date:
            q = q.where(quote_marks.c.date == date)
        if code:
            q = q.where(quote_marks.c.code == code)
        with self.engine.connect() as conn:
            rows = conn.execute(q.order_by(quote_marks.c.date.desc(), quote_marks.c.created_at.desc())).all()
        return [{"date": r.date, "code": r.code, "user_id": r.user_id, "username": r.username, "tag": r.tag, "note": r.note,
                 "created_at": r.created_at.isoformat(timespec="seconds") + "Z"} for r in rows]
