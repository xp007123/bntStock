"""预热：行情版本一变，就在后台把几样“全市场算一次”的东西算好（情绪、吃哪碗饭、行业拥挤度）。

不预热也不会错，只是每个新版本第一个打开页面的人要等十几秒。任何一步失败都只记一行日志，不影响服务。
"""
from __future__ import annotations

import logging
import threading

log = logging.getLogger("sixiang.warm")
_stop = threading.Event()
_thread: threading.Thread | None = None
CHECK_SECONDS = 60


def once(store) -> list[str]:
    from . import crowd, exposure, mood
    done = []
    for name, job in (("mood", mood.load), ("mood-snapshot", mood.save_latest), ("exposure", exposure.factors), ("crowd", crowd.load)):
        try:
            job(store)
            done.append(name)
        except Exception as exc:      # noqa: BLE001
            log.warning("预热 %s 失败：%s", name, exc)
    return done


def _loop(store) -> None:
    seen = None
    while not _stop.is_set():
        try:
            version = store.snapshot().version_id
        except Exception:             # noqa: BLE001 —— 还没有行情版本
            version = None
        if version and version != seen:
            once(store)
            seen = version
        _stop.wait(CHECK_SECONDS)


def start(store) -> None:
    global _thread
    if _thread and _thread.is_alive():
        return
    _stop.clear()
    _thread = threading.Thread(target=_loop, args=(store,), name="sixiang-warm", daemon=True)
    _thread.start()


def stop() -> None:
    _stop.set()
