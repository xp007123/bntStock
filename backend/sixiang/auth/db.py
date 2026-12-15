"""业务数据库（账号与会话）。默认 SQLite，SIXIANG_DATABASE_URL 可切换到 PostgreSQL / MySQL。"""
from __future__ import annotations

from sqlalchemy import (Boolean, Column, DateTime, Float, Integer, LargeBinary, MetaData, String, Table, Text, UniqueConstraint, create_engine, event)
from sqlalchemy.dialects import mysql
from sqlalchemy.engine import Engine

metadata = MetaData()

# 长 JSON 字段：MySQL 的 VARCHAR 受行宽 65535 字节限制，用 MEDIUMTEXT；SQLite 里就是 TEXT
LongText = Text().with_variant(mysql.MEDIUMTEXT(), "mysql")

users = Table(
    "users", metadata,
    Column("id", Integer, primary_key=True),
    Column("username", String(40), nullable=False),
    Column("username_key", String(40), nullable=False, unique=True),   # 小写，用于唯一与登录匹配
    Column("phone", String(20), nullable=False, unique=True),
    Column("password_hash", String(255), nullable=False),
    Column("status", String(16), nullable=False),                      # pending / active / rejected / disabled
    Column("is_admin", Boolean, nullable=False, default=False),
    Column("created_at", DateTime(), nullable=False),
    Column("reviewed_at", DateTime()),
    Column("reviewed_by", Integer),
    Column("review_note", String(200)),
    Column("last_login_at", DateTime()),
)

sessions = Table(
    "sessions", metadata,
    Column("token_hash", String(64), primary_key=True),                # 只存会话令牌的哈希
    Column("user_id", Integer, nullable=False, index=True),
    Column("created_at", DateTime(), nullable=False),
    Column("expires_at", DateTime(), nullable=False),
)


def make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        engine = create_engine(url, future=True, connect_args={"check_same_thread": False})
    else:
        # MySQL 等服务端数据库：连接前探活，定期回收，避免 wait_timeout 断开后报错
        engine = create_engine(url, future=True, pool_pre_ping=True, pool_recycle=1800)
    if url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _pragma(conn, _record):
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
    metadata.create_all(engine)
    return engine


# ---------------------------------------------------------------- 我的条件 / 我的形态（按用户）

user_conditions = Table(
    "user_conditions", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, nullable=False, index=True),
    Column("fingerprint", String(40), nullable=False),
    Column("name", String(120), nullable=False),
    Column("condition_json", LongText, nullable=False),
    Column("source_job", String(20)),
    Column("created_at", DateTime(), nullable=False),
    UniqueConstraint("user_id", "fingerprint"),
)

user_patterns = Table(
    "user_patterns", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, nullable=False, index=True),
    Column("fingerprint", String(40), nullable=False),
    Column("name", String(120), nullable=False),
    Column("rule_json", LongText, nullable=False),
    Column("last_job", String(20)),
    Column("updated_at", DateTime(), nullable=False),
    UniqueConstraint("user_id", "fingerprint"),
)


# ---------------------------------------------------------------- 判断：封存与揭晓

judgments = Table(
    "judgments", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, nullable=False, index=True),
    Column("kind", String(16), nullable=False),            # stock / option
    Column("code", String(12), nullable=False),
    Column("name", String(40), nullable=False),
    Column("horizon", Integer, nullable=False),
    Column("fee", String(16)),                              # 期权费（小数）
    Column("asof", String(10), nullable=False),             # 封存时的行情日期（以该日收盘为起点）
    Column("data_version", String(60), nullable=False),
    Column("question", String(200), nullable=False),
    Column("prediction_json", LongText, nullable=False),
    Column("status", String(12), nullable=False),           # sealed / settled
    Column("due_estimate", String(10), nullable=False),     # 按工作日估算的揭晓日（不含节假日）
    Column("outcome_json", LongText),
    Column("created_at", DateTime(), nullable=False),
    Column("settled_at", DateTime()),
)

# ---------------------------------------------------------------- 自选股（按用户）

watchlist = Table(
    "watchlist", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, nullable=False, index=True),
    Column("code", String(12), nullable=False),
    Column("created_at", DateTime(), nullable=False),
    UniqueConstraint("user_id", "code"),
)

# ---------------------------------------------------------------- 群聊（见 docs/群聊-需求与架构.md）

rooms = Table(
    "rooms", metadata,
    Column("id", Integer, primary_key=True),
    Column("user_id", Integer, nullable=False, index=True),
    Column("title", String(80), nullable=False),
    Column("topic_json", LongText, nullable=False),          # {"kind": "stock", "code": ..., "name": ..., "brief": ...}
    Column("members_json", LongText, nullable=False),        # 现在群里的嘉宾 id，按座次
    Column("status", String(16), nullable=False),            # idle 空闲 / playing 演出中 / interrupted 被打断
    Column("summary", LongText),                             # 更早聊天记录的摘要
    Column("created_at", DateTime(), nullable=False),
    Column("updated_at", DateTime(), nullable=False),
)

room_messages = Table(
    "room_messages", metadata,
    Column("id", Integer, primary_key=True),
    Column("room_id", Integer, nullable=False, index=True),
    Column("seq", Integer, nullable=False),                  # 群内序号，断线续传用
    Column("role", String(12), nullable=False),              # host / guest / user / system
    Column("persona_id", String(40)),
    Column("name", String(40), nullable=False),
    Column("text", LongText, nullable=False),
    Column("reply_to", Integer),
    Column("cards_json", LongText),
    Column("data_json", LongText),
    Column("meta_json", LongText),
    Column("created_at", DateTime(), nullable=False, index=True),
    UniqueConstraint("room_id", "seq"),
)

# 角色卡的历史版本。仓库里 room/personas/*.md 是出厂设置；管理端每保存一次，这里多一行。
persona_versions = Table(
    "persona_versions", metadata,
    Column("id", Integer, primary_key=True),
    Column("persona_id", String(40), nullable=False, index=True),
    Column("version", Integer, nullable=False),
    Column("content", LongText, nullable=False),             # 整张角色卡（Markdown，带头部）
    Column("note", String(200)),                             # 这一版改了什么
    Column("created_by", Integer),
    Column("created_at", DateTime(), nullable=False),
    UniqueConstraint("persona_id", "version"),
)

persona_settings = Table(
    "persona_settings", metadata,
    Column("persona_id", String(40), primary_key=True),
    Column("current_version", Integer),                      # 空 = 用出厂设置
    Column("enabled", Boolean, nullable=False, default=True),      # 停用后不能再被拉进群
    Column("in_default", Boolean, nullable=False, default=False),  # 开群时默认拉进来
    Column("sort", Integer, nullable=False, default=0),            # 座次
    Column("updated_at", DateTime(), nullable=False),
)

# 深聊的开关。没有记录 = 开着（装了深聊包就能聊）；管理端关掉后在这里记一行。
persona_deep = Table(
    "persona_deep", metadata,
    Column("persona_id", String(40), primary_key=True),
    Column("enabled", Boolean, nullable=False, default=True),
    Column("updated_at", DateTime(), nullable=False),
)

# 量化选股名单。pick_days 记“这一天取过没有、取到几只”（取到 0 只也要记，免得反复去取）。
pick_days = Table(
    "pick_days", metadata,
    Column("strategy", String(40), primary_key=True),
    Column("date", String(10), primary_key=True),
    Column("count", Integer, nullable=False),
    Column("fetched_at", DateTime(), nullable=False),
)

picks = Table(
    "picks", metadata,
    Column("id", Integer, primary_key=True),
    Column("strategy", String(40), nullable=False),
    Column("date", String(10), nullable=False, index=True),
    Column("code", String(12), nullable=False),
    Column("name", String(40), nullable=False),
    Column("rank", Integer, nullable=False),                 # 名单里的顺序，1 是竞价涨幅最高
    Column("detail_json", LongText),                         # 出名单时的原始数字（竞价涨幅、涨停价等）
    UniqueConstraint("strategy", "date", "code"),
)

pick_pools = Table(
    "pick_pools", metadata,                                   # 选股用的候选池（文哥：每周一次的基本面初筛结果）
    Column("strategy", String(40), primary_key=True),
    Column("week", String(10), primary_key=True),             # 这一周的周一
    Column("pool_json", LongText, nullable=False),            # [{code, name, undistri}]
    Column("created_at", DateTime(), nullable=False),
)

# 券商场外期权报价（香草报价分析）。quote_days 记“这家券商这一天的报价进来没有、多少条、从哪来”。
quote_days = Table(
    "quote_days", metadata,
    Column("date", String(10), primary_key=True),             # 报价日
    Column("broker", String(40), primary_key=True),
    Column("source", String(16), nullable=False),             # excel / feishu
    Column("filename", String(200)),
    Column("count", Integer, nullable=False),                 # 报价条数（一只票一个行权价一个期限算一条）
    Column("uploaded_at", DateTime(), nullable=False),
    Column("uploaded_by", String(40)),
)

option_quotes = Table(
    "option_quotes", metadata,
    Column("id", Integer, primary_key=True),
    Column("date", String(10), nullable=False, index=True),
    Column("broker", String(40), nullable=False),
    Column("code", String(12), nullable=False, index=True),   # 和行情库一样的写法：sz000001 / sh510050
    Column("name", String(40)),
    Column("kind", String(8), nullable=False),                # stock / etf
    Column("strike", Integer, nullable=False),                # 行权价占期初价的百分比：100 平值，105 虚值，80 实值
    Column("tenor", Integer, nullable=False),                 # 期限，月
    Column("fee", Float, nullable=False),                     # 期权费占名义本金（小数）
    Column("cap", Float),                                     # 交易规模上限（万元），没写就空
    UniqueConstraint("date", "broker", "code", "strike", "tenor"),
)

# 报价异常的人工标记：一个人对一只票在一个报价日只留一条（再标就是改）
quote_caps = Table(
    "quote_caps", metadata,                                   # 券商给每只票的额度（万元）。来自额度表，和报价分开存，谁先传都行
    Column("date", String(10), primary_key=True),
    Column("broker", String(40), primary_key=True),
    Column("code", String(12), primary_key=True),
    Column("cap", Float, nullable=False),
    Column("created_at", DateTime(), nullable=False),
)

quote_results = Table(
    "quote_results", metadata,                                # 每个报价日算好的分析结果（压缩的 JSON）。页面直接读，不用每次现算
    Column("date", String(10), primary_key=True),
    Column("key", String(600), nullable=False),               # 算的时候用的报价版本 + 行情版本；对不上说明该重算了
    Column("body", LargeBinary(2 ** 24 - 1), nullable=False),
    Column("created_at", DateTime(), nullable=False),
)

quote_marks = Table(
    "quote_marks", metadata,
    Column("id", Integer, primary_key=True),
    Column("date", String(10), nullable=False, index=True),
    Column("code", String(12), nullable=False),
    Column("user_id", Integer, nullable=False),
    Column("username", String(40), nullable=False),
    Column("tag", String(16), nullable=False),                # 关注 / 能做 / 不碰
    Column("note", Text),
    Column("created_at", DateTime(), nullable=False),
    UniqueConstraint("date", "code", "user_id"),
)

# 报价日那天查到的事件（限售解禁、公告）。按报价日存，保留“当时知道什么”。
quote_events = Table(
    "quote_events", metadata,
    Column("id", Integer, primary_key=True),
    Column("date", String(10), nullable=False, index=True),   # 报价日（哪一天查的）
    Column("code", String(12), nullable=False),
    Column("kind", String(12), nullable=False),               # unlock 限售解禁 / notice 公告
    Column("event_date", String(10), nullable=False),         # 事件发生的日子
    Column("value", Float),                                   # 解禁：占流通股的百分比
    Column("text", Text),                                     # 解禁：股份类型；公告：标题
    Column("url", String(300)),
    Column("created_at", DateTime(), nullable=False),
)
