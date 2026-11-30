"""报价的定时任务：工作日到点去读飞书报价表；收盘后补 ETF 日线。

启用：环境变量 SIXIANG_QUOTES_AT=09:30,11:30,14:00（北京时间，可以写几个时刻；表没改过就不会重复入库）。
ETF 日线在 SIXIANG_ETF_AT（默认 17:50，在个股行情同步之后）同步。没设 SIXIANG_QUOTES_AT 时两样都不跑，管理页上可以手动点。
启动时如果当天已过某个时刻，补跑一次。
"""
from __future__ import annotations

import datetime as dt
import logging
import threading

log = logging.getLogger(__name__)
CN_TZ = dt.timezone(dt.timedelta(hours=8))


def _parse(at: str) -> dt.time:
    parts = [int(x) for x in at.strip().split(":")]
    return dt.time(*(parts + [0])[:3])


class QuoteSchedule:
    def __init__(self, service, feishu_at: str, etf_at: str = "17:50"):
        self.service = service
        self.jobs = [(_parse(t), "feishu") for t in feishu_at.split(",") if t.strip()] + [(_parse(etf_at), "etf")]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="quotes", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self, what: str) -> None:
        try:
            if what == "feishu":
                for r in self.service.fetch_all_feishu():
                    log.info("飞书报价 %s：%s", r.get("broker"), r.get("message"))
            else:
                log.info("ETF 日线：%s", self.service.sync_etf().get("message"))
        except Exception:  # noqa: BLE001
            log.exception("报价定时任务 %s 出错", what)

    def _loop(self) -> None:
        now = dt.datetime.now(CN_TZ)
        if now.weekday() < 5:                        # 启动时补跑：今天已经过了的时刻，各类只补一次
            done = set()
            for t, what in sorted(self.jobs):
                if t <= now.time() and what not in done:
                    self._run(what)
                    done.add(what)
        while not self._stop.is_set():
            now = dt.datetime.now(CN_TZ)
            nxt = min(((self._next(now, t), what) for t, what in self.jobs), key=lambda x: x[0])
            if self._stop.wait((nxt[0] - now).total_seconds()):
                return
            self._run(nxt[1])

    @staticmethod
    def _next(now: dt.datetime, at: dt.time) -> dt.datetime:
        t = now.replace(hour=at.hour, minute=at.minute, second=at.second, microsecond=0)
        if t <= now:
            t += dt.timedelta(days=1)
        while t.weekday() >= 5:
            t += dt.timedelta(days=1)
        return t
