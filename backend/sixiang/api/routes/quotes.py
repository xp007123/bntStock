"""券商期权报价（内部）：上传报价表、看异常和统计、标记、给问期权用。只有管理员能用。"""
from __future__ import annotations

import datetime as dt
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from ...auth.deps import require_admin
from ...auth.service import User
from ...quotes.parse import QuoteFileError
from ...quotes.store import MARK_TAGS

router = APIRouter(prefix="/api/quotes", tags=["quotes"], dependencies=[Depends(require_admin)])
MAX_FILE = 20 * 1024 * 1024


def _svc(request: Request):
    return request.app.state.quotes


def _date(date: str | None) -> str | None:
    if date:
        try:
            dt.date.fromisoformat(date)
        except ValueError as exc:
            raise HTTPException(422, "日期格式不对") from exc
    return date


@router.get("/card")
def card(request: Request):
    return _svc(request).card()


@router.get("")
def day(request: Request, date: str | None = None):
    return _svc(request).day(_date(date))


@router.get("/uploads")
def uploads(request: Request):
    return {"items": _svc(request).store.days()}


@router.get("/stock/{code}")
def stock(request: Request, code: str, date: str | None = None):
    return _svc(request).stock(code.lower(), _date(date))


@router.get("/stock/{code}/notices")
def notices(request: Request, code: str, date: str):
    """个股展开：报价日之前一个月到现在的公司公告（iFinD）。"""
    return _svc(request).notices(code.lower(), _date(date))


@router.get("/jobs")
def jobs(request: Request):
    """飞书取数、ETF 日线同步最近一次的结果。"""
    return _svc(request).job_status()


@router.post("/jobs/{what}")
def run_job(request: Request, what: Literal["feishu", "etf", "events"]):
    """手动跑一次（后台运行，结果看 /jobs）。飞书手动跑时，表没变也重新入库。"""
    import threading
    svc = _svc(request)
    fn = {"feishu": lambda: svc.fetch_all_feishu(force=True), "etf": svc.sync_etf, "events": svc.sync_events}[what]
    threading.Thread(target=fn, daemon=True).start()
    return {"state": "started"}


@router.get("/ask/{code}")
def for_ask(request: Request, code: str):
    """问期权页：这只票最近一份各家券商的平值报价。"""
    return {"quotes": _svc(request).for_ask(code.lower())}


@router.post("/upload")
async def upload(request: Request, broker: str = Query(..., max_length=40), filename: str = Query("", max_length=200),
                 date: str | None = None, admin: User = Depends(require_admin)):
    """上传一份报价表（请求体就是 .xlsx 文件本身）。同一家券商同一天再传一次会整份覆盖。"""
    data = await request.body()
    if not data:
        raise HTTPException(422, "文件是空的")
    if len(data) > MAX_FILE:
        raise HTTPException(413, "文件太大（超过 20MB）")
    try:
        return _svc(request).upload(data, filename, broker, _date(date), admin.username)
    except (QuoteFileError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


class RemoveBody(BaseModel):
    date: str
    broker: str


@router.post("/remove")
def remove(request: Request, body: RemoveBody):
    """删掉传错的一份（这家券商这一天的报价）。"""
    if not _svc(request).store.remove(_date(body.date), body.broker):
        raise HTTPException(404, "没有这份报价")
    return {"ok": True}


class RenameBody(BaseModel):
    old: str = Field(max_length=40)
    new: str = Field(min_length=1, max_length=40)


@router.post("/rename")
def rename(request: Request, body: RenameBody):
    """改券商名：这家所有日子的报价一起改（上传时名字写错了、或者一开始不知道是哪家）。"""
    new = body.new.strip()
    if not new:
        raise HTTPException(422, "新名字不能是空的")
    try:
        return {"ok": True, "days": _svc(request).store.rename(body.old, new)}
    except KeyError as exc:
        raise HTTPException(404, "没有这家券商的报价") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class MarkBody(BaseModel):
    date: str
    code: str = Field(max_length=12)
    tag: Literal[MARK_TAGS]  # type: ignore[valid-type]
    note: str | None = Field(None, max_length=500)


class UnmarkBody(BaseModel):
    date: str
    code: str


@router.post("/marks")
def mark(request: Request, body: MarkBody, admin: User = Depends(require_admin)):
    _svc(request).store.mark(_date(body.date), body.code.lower(), admin.id, admin.username, body.tag, (body.note or "").strip() or None)
    return {"ok": True}


@router.post("/marks/remove")
def unmark(request: Request, body: UnmarkBody, admin: User = Depends(require_admin)):
    _svc(request).store.unmark(_date(body.date), body.code.lower(), admin.id)
    return {"ok": True}
