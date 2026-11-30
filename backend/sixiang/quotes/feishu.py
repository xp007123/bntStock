"""从公开的飞书表格读报价（不用登录、不用浏览器）。

飞书没有对外公开这套接口和数据格式，下面是 2026-11-30 对国泰君安风险管理那张表实测出来的（见 docs/期权报价-调研记录.md 第 3 节）：
1. GET 文档链接，拿匿名会话的 cookie；
2. GET /space/api/wiki/v2/tree/get_node/ → 表格的 token 和标题（标题里带报价日）；
3. POST /space/api/v3/sheet/client_vars → 整本表的快照：分页清单、每个分页的数据块（gzip + base64 的 protobuf）；
   不在快照里的数据块用 GET /space/api/v3/sheet/block 补取。
4. 数据块里有数值池、文本池、格子描述表（类型 2 = 数字，3 / 6 = 文本，以及在池里的位置）和逐格的索引（varint），拼回表格。

飞书一改格式这里就会出错；出错时抛 FeishuError，不入库，管理页提示，当天可以手动上传 Excel 补。
"""
from __future__ import annotations

import base64
import gzip
import json
import random
import re
import struct
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
SCHEMA_VERSION = 9


class FeishuError(RuntimeError):
    pass


@dataclass
class FeishuSheet:
    title: str            # 文档标题，如 GJRM_Call_Snowball_20261130
    sheet: str            # 分页名
    revision: int | None  # 文档版本号，变了说明表改过
    rows: list[tuple]     # 整页的格子，空格子是 None


# ---------------------------------------------------------------- protobuf（没有 schema，只按线格式拆）
def _varint(b: bytes, i: int) -> tuple[int, int]:
    r = s = 0
    while True:
        if i >= len(b):
            raise ValueError("varint 越界")
        x = b[i]
        i += 1
        r |= (x & 0x7F) << s
        s += 7
        if x < 0x80:
            return r, i


def _fields(b: bytes) -> list[tuple[int, int, object]]:
    out, i = [], 0
    while i < len(b):
        key, i = _varint(b, i)
        f, wt = key >> 3, key & 7
        if f == 0:
            raise ValueError("字段号为 0")
        if wt == 0:
            v, i = _varint(b, i)
        elif wt == 1:
            v, i = b[i:i + 8], i + 8
        elif wt == 5:
            v, i = b[i:i + 4], i + 4
        elif wt == 2:
            n, i = _varint(b, i)
            v, i = b[i:i + n], i + n
        else:
            raise ValueError(f"不认识的线类型 {wt}")
        if i > len(b):
            raise ValueError("长度越界")
        out.append((f, wt, v))
    return out


def _one(b: bytes, f: int) -> bytes:
    for ff, wt, v in _fields(b):
        if ff == f and wt == 2:
            return v
    raise FeishuError(f"数据块里找不到字段 {f}，飞书可能改了格式")


def _ints(b: bytes) -> dict[int, int]:
    return {f: v for f, wt, v in _fields(b) if wt == 0}


def _unzip(s: str) -> bytes:
    return gzip.decompress(base64.b64decode(s))


def decode_block(raw: bytes) -> tuple[tuple[int, int, int, int], list[list]]:
    """一个数据块 → ((行起, 列起, 行止, 列止), 格子)。行止、列止不含。"""
    body = _one(_one(raw, 1), 2)
    kind = _ints(body).get(1)
    cells = _one(body, kind)
    rng = _ints(_one(cells, 1))
    r0, c0, r1, c1 = rng.get(1, 0), rng.get(2, 0), rng.get(3, 0), rng.get(4, 0)
    pool = _one(cells, 2)
    nums_raw = next((v for f, wt, v in _fields(pool) if f == 1 and wt == 2), b"")
    nums = struct.unpack(f"<{len(nums_raw) // 8}d", nums_raw) if nums_raw else ()
    texts = [v.decode("utf-8", "replace") for f, wt, v in _fields(pool) if f == 2 and wt == 2]
    grid = _one(cells, 6)
    desc = [_ints(v) for f, wt, v in _fields(grid) if f == 2 and wt == 2]
    index_raw = next((v for f, wt, v in _fields(grid) if f == 1 and wt == 2), b"")
    idx, i = [], 0
    while i < len(index_raw):
        v, i = _varint(index_raw, i)
        idx.append(v)
    nrow, ncol = r1 - r0, c1 - c0
    if nrow <= 0 or ncol <= 0 or len(idx) != nrow * ncol:
        raise FeishuError(f"格子数对不上：{nrow} 行 × {ncol} 列，索引 {len(idx)} 个")

    def val(k: int):
        if k >= len(desc):
            raise FeishuError("格子索引超出描述表")
        e = desc[k]
        t, p = e.get(1), e.get(2, 0)
        if t == 2:
            return nums[p] if p < len(nums) else None
        if t in (3, 6):
            return texts[p] if p < len(texts) else None
        return None

    return (r0, c0, r1, c1), [[val(idx[r * ncol + c]) for c in range(ncol)] for r in range(nrow)]


def _sheet_names(top: bytes, ids: set[str]) -> dict[str, str]:
    """分页清单（protobuf）里找“分页 id + 名字”：同一条消息里一个文本是已知的分页 id，另一个就是名字。"""
    names: dict[str, str] = {}

    def walk(b: bytes, depth: int = 0):
        if depth > 8:
            return
        try:
            items = _fields(b)
        except ValueError:
            return
        texts = []
        for f, wt, v in items:
            if wt != 2:
                continue
            try:
                s = v.decode("utf-8")
                if s.isprintable() and s:
                    texts.append(s)
            except UnicodeDecodeError:
                pass
            walk(v, depth + 1)
        hit = [s for s in texts if s in ids]
        other = [s for s in texts if s not in ids and not s.startswith("#")]
        if hit and other and hit[0] not in names:
            names[hit[0]] = other[0]

    walk(top)
    return names


# ---------------------------------------------------------------- 取数
def _wiki_token(url: str) -> tuple[str, str]:
    u = urlparse(url)
    m = re.search(r"/wiki/([A-Za-z0-9]+)", u.path)
    if not m:
        raise FeishuError("链接里没有 /wiki/…")
    return f"{u.scheme}://{u.netloc}", m.group(1)


def fetch_sheet(url: str, sheet_name: str, client: httpx.Client | None = None) -> FeishuSheet:
    base, wiki = _wiki_token(url)
    own = client is None
    # 飞书是国内站点，直连；不走环境变量里的代理（本机开着代理时，走代理连飞书会被断开）
    c = client or httpx.Client(headers={"User-Agent": UA}, follow_redirects=True, timeout=30, trust_env=False)
    try:
        r = c.get(f"{base}/wiki/{wiki}")
        if r.status_code != 200:
            raise FeishuError(f"打不开文档：HTTP {r.status_code}")
        node = c.get(f"{base}/space/api/wiki/v2/tree/get_node/", params={"wiki_token": wiki, "expand_shortcut": "true"}).json()
        data = node.get("data") or {}
        token, title = data.get("obj_token"), data.get("title") or ""
        if node.get("code") != 0 or not token:
            raise FeishuError(f"找不到文档对应的表格：{node.get('msg') or node.get('code')}")
        body = {"memberId": random.randint(10 ** 13, 10 ** 14 - 1), "schemaVersion": SCHEMA_VERSION, "openType": 0,
                "token": token, "sheetRange": {"sheetId": ""}, "clientVersion": "v0.0.1"}
        csrf = c.cookies.get("_csrf_token") or ""
        r = c.post(f"{base}/space/api/v3/sheet/client_vars", json=body, headers={"X-CSRFToken": csrf, "Referer": f"{base}/wiki/{wiki}"})
        cv = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
        if r.status_code != 200 or cv.get("code") not in (0, None) or "data" not in cv:
            raise FeishuError(f"取表格快照失败：HTTP {r.status_code} {str(cv.get('msg') or r.text[:80])}")
        d = cv["data"]
        snap = d.get("snapshot") or {}
        try:
            metas = json.loads(_unzip(snap["gzipBlockMeta"]))
            names = _sheet_names(_unzip(snap["gzipTopSnapshot"]), set(metas))
        except (KeyError, ValueError, OSError) as exc:
            raise FeishuError(f"表格快照的格式不认识：{exc}") from exc
        sid = next((i for i, n in names.items() if n.strip() == sheet_name), None)
        if not sid:
            raise FeishuError(f"表里没有“{sheet_name}”这个分页（有：{'、'.join(names.values())}）")
        blocks = dict(snap.get("blocks") or {})
        parts = []
        for m in metas[sid].get("cellBlockMetas") or []:
            bid = m["blockId"]
            if bid not in blocks:
                rb = c.get(f"{base}/space/api/v3/sheet/block", params={"token": token, "block_token": bid, "schema_version": SCHEMA_VERSION, "blockIds": bid},
                           headers={"Referer": f"{base}/wiki/{wiki}"}).json()
                got = ((rb.get("data") or {}).get("blocks") or {}).get(bid)
                if not got:
                    raise FeishuError(f"补取数据块失败：{rb.get('msg') or rb.get('code')}")
                blocks[bid] = got
            try:
                parts.append(decode_block(_unzip(blocks[bid])))
            except (ValueError, OSError, struct.error) as exc:
                raise FeishuError(f"数据块解不开，飞书可能改了格式：{exc}") from exc
        if not parts:
            raise FeishuError(f"“{sheet_name}”分页里没有数据")
        nrow = max(p[0][2] for p in parts)
        ncol = max(p[0][3] for p in parts)
        rows = [[None] * ncol for _ in range(nrow)]
        for (r0, c0, _r1, _c1), cells in parts:
            for i, line in enumerate(cells):
                rows[r0 + i][c0:c0 + len(line)] = line
        return FeishuSheet(title=title, sheet=sheet_name, revision=d.get("revision"), rows=[tuple(r) for r in rows])
    except httpx.HTTPError as exc:
        raise FeishuError(f"连不上飞书：{exc}") from exc
    finally:
        if own:
            c.close()
