"""报价和人工标记的存取。"""
from __future__ import annotations

import datetime as dt

import pandas as pd
from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import Engine

from ..auth.db import option_quotes, quote_days, quote_events, quote_marks

MARK_TAGS = ("关注", "能做", "不碰")


def _now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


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

    def remove(self, date: str, broker: str) -> bool:
        with self.engine.begin() as conn:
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
        return f"{len(d)}:{max((x['uploaded_at'] for x in d), default='')}:{'|'.join(sorted(x['broker'] for x in d))[:200]}:{ev[0]}:{ev[1]}"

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
        with self.engine.connect() as conn:
            rows = conn.execute(q).all()
        return pd.DataFrame([r._mapping for r in rows], columns=["date", "broker", "code", "name", "kind", "strike", "tenor", "fee", "cap"])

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
