import { Link } from 'react-router-dom'
import type { RoomCard } from '../../api/client'
import { fmtBig, fmtPct, fmtPrice, trendClass } from '../../lib/format'
import ExposureBar from '../../components/ExposureBar'
import { horizonText } from '../ask/horizons'
import { Gauge } from '../market/MoodCard'

const CROWD = { hot: '很挤', warm: '偏挤', cold: '很冷清' }
const pct = (v: number | null | undefined) => (v == null ? '—' : `${Math.round(v * 100)}%`)

/** 概率条：橙色是“相似的时候”，竖线是平时。和自选卡同一种画法。 */
function ProbBar({ prob, base }: { prob: number; base?: number | null }) {
  return (
    <div className="watch-bar" aria-hidden="true">
      <i style={{ width: `${Math.max(0, Math.min(1, prob)) * 100}%` }} />
      {base != null && <u style={{ left: `${base * 100}%` }} />}
    </div>
  )
}

/**
 * 数据卡：角色说“我查了”的时候挂在消息下面。
 * 上面的数字全部来自引擎，不是模型写的；模型嘴上说什么，不影响这张卡。
 */
export default function DataCard({ card }: { card: RoomCard }) {
  const c = card
  if (c.type === 'outlook' || c.type === 'option') {
    const option = c.type === 'option'
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · {horizonText(c.horizon)}{option ? `平值看涨（期权费 ${(c.fee * 100).toFixed(1)}%）能回本的比例` : '后在涨的比例'}</span>
        <div className="data-main"><b className="num">{pct(c.prob)}</b><ProbBar prob={c.prob} base={c.base_prob} /></div>
        <span className="data-foot">和现在相似的 {c.n} 个时候 · 平时 {pct(c.base_prob)}
          {!option && c.mean != null && <> · 平均 <em className={`num ${trendClass(c.mean)}`}>{fmtPct(c.mean, 1)}</em></>}
          {option && c.payoff_mean != null && <> · 扣费后平均 <em className={`num ${trendClass(c.payoff_mean)}`}>{fmtPct(c.payoff_mean, 1)}</em></>}
        </span>
      </div>
    )
  }
  if (c.type === 'recent') {
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 最近走势 · {c.date}</span>
        <div className="data-row">
          <span>收盘 <b className="num">{fmtPrice(c.close)}</b></span>
          {[['1 周', c.r5], ['1 个月', c.r20], ['3 个月', c.r60]].map(([label, v]) => v != null && (
            <span key={label as string}>{label} <em className={`num ${trendClass(v as number)}`}>{fmtPct(v as number, 1)}</em></span>
          ))}
        </div>
        <span className="data-foot">比一年高点低 {pct(Math.abs(c.off_high))}{c.vol_ratio != null && <> · 近 5 天成交量是前 60 天的 {c.vol_ratio.toFixed(1)} 倍</>}</span>
      </div>
    )
  }
  if (c.type === 'financials') {
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 基本面和估值</span>
        <div className="data-row">
          <span>市盈率 <b className="num">{c.ttm_loss ? '亏损' : c.pe_ttm != null ? c.pe_ttm.toFixed(1) : '—'}</b></span>
          <span>市净率 <b className="num">{c.pb != null ? c.pb.toFixed(2) : '—'}</b></span>
          <span>负债率 <b className="num">{pct(c.debt_ratio)}</b></span>
          <span>总市值 <b className="num">{fmtBig(c.total_mcap)}</b></span>
        </div>
        <span className="data-foot">最新一期{c.report ? `（${c.report}）` : ''}：营收同比 <em className={`num ${trendClass(c.revenue_yoy)}`}>{fmtPct(c.revenue_yoy, 0)}</em>
          ，净利润同比 <em className={`num ${trendClass(c.profit_yoy)}`}>{fmtPct(c.profit_yoy, 0)}</em></span>
      </div>
    )
  }
  if (c.type === 'compare') {
    return (
      <div className="data-card">
        <span className="data-title">两只对着看 · {horizonText(c.horizon)}后在涨的比例</span>
        {(c.items as any[]).map(x => (
          <div key={x.code} className="data-main compact"><span>{x.name}</span><b className="num">{pct(x.prob)}</b><ProbBar prob={x.prob} base={x.base_prob} /></div>
        ))}
      </div>
    )
  }
  if (c.type === 'picks') {
    const hit = c.hit as any
    const h = hit?.headline
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 在不在选股名单里</span>
        {!hit ? <span className="data-foot">不在最近一次的名单里</span> : (
          <>
            <div className="data-row">
              <span><Link to={`/picks/${hit.strategy ?? 'sjm'}?date=${hit.date}`}>{hit.name}</Link> <b className="num">第 {hit.rank} 名</b></span>
              <span>{hit.date}</span>
              {hit.auction_pct != null && <span>竞价 <em className={`num ${trendClass(hit.auction_pct)}`}>{fmtPct(hit.auction_pct, 1)}</em></span>}
            </div>
            {hit.facts?.length > 0 && <span className="data-foot">{hit.facts.join('；')}</span>}
            {h && <span className="data-foot">名单过去 {h.days} 个交易日：当天封板 {(h.sealed_rate * 100).toFixed(1)}%{h.market_sealed_rate != null && <>（全市场 {(h.market_sealed_rate * 100).toFixed(1)}%）</>}</span>}
          </>
        )}
      </div>
    )
  }
  if (c.type === 'methods') {
    const hits = c.hits as any[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 今天符合哪些常见买法</span>
        {hits.length === 0 ? <span className="data-foot">{c.checked} 种常见买法，今天一种都不符合。</span> : hits.map(h => (
          <div key={h.method} className="data-row"><span><b>{h.method}</b></span>
            <span>历史上之后 {h.horizon} 天在涨 <b className="num">{pct(h.win_rate)}</b></span></div>
        ))}
        <Link to="/patterns" className="data-link">去方法库看</Link>
      </div>
    )
  }
  if (c.type === 'limitup') {
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 历史上涨停之后</span>
        {c.n === 0 ? <span className="data-foot">最近 {c.days} 个交易日里没有涨停过。</span> : (
          <>
            <div className="data-row">
              <span>涨停过 <b className="num">{c.n}</b> 次</span>
              {c.next_up != null && <span>第二天还在涨 <b className="num">{pct(c.next_up)}</b></span>}
              {c.next_mean != null && <span>第二天平均 <em className={`num ${trendClass(c.next_mean)}`}>{fmtPct(c.next_mean, 1)}</em></span>}
              {c.week_mean != null && <span>一周后平均 <em className={`num ${trendClass(c.week_mean)}`}>{fmtPct(c.week_mean, 1)}</em></span>}
            </div>
            <span className="data-foot">最近 {c.days} 个交易日{c.streak > 0 ? ` · 现在连着 ${c.streak} 天涨停` : ''}{c.next_n < 10 ? ' · 次数不多，只能当参考' : ''}</span>
          </>
        )}
      </div>
    )
  }
  if (c.type === 'sector') {
    const top = c.top as { code: string; name: string; pct: number }[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 在{c.sector}里的位置</span>
        <div className="data-row">
          <span>当天 <em className={`num ${trendClass(c.pct)}`}>{fmtPct(c.pct, 1)}</em></span>
          <span>行业里排第 <b className="num">{c.rank}</b> / {c.n}</span>
          <span>上涨 <b className="num">{c.up}</b> 只</span>
          <span>涨停 <b className="num">{c.limit}</b> 只</span>
        </div>
        <span className="data-foot">涨得最多的：{top.map(t => `${t.name} ${fmtPct(t.pct, 1)}`).join('、')}</span>
      </div>
    )
  }
  if (c.type === 'exposure') {
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 它吃哪碗饭</span>
        <span className="data-say">{c.summary}</span>
        <ExposureBar shares={c.shares} sector={c.sector} />
        {c.external && <span className="data-foot">还明显{c.external.corr > 0 ? `跟着${c.external.name}走` : `和${c.external.name}反着走`}：去掉大盘的影响后，近一年和再往前一年都是这样{c.external.move != null && <>。{c.external.name}主力合约近 20 个交易日 <b className={trendClass(c.external.move)}>{fmtPct(c.external.move, 1)}</b></>}</span>}
        {c.heat && <span className="data-foot">人气排全市场第 <b>{c.heat.rank}</b>{c.heat.prev != null && c.heat.prev !== c.heat.rank && `（前一天第 ${c.heat.prev}）`}{c.heat.lesson && `，是最热的那一批。${c.heat.lesson}`}</span>}
        {c.crowd && c.crowd.level !== 'normal' && (
          <span className="data-foot">{c.crowd.sector}行业现在<b>{CROWD[c.crowd.level as keyof typeof CROWD]}</b>：成交占全市场 {(c.crowd.share * 100).toFixed(1)}%，比过去三年 {pct(c.crowd.pos)} 的日子高
            {c.crowd.level === 'hot' && '。历史上挤到这个程度之后的两三个月，行业多半跑不赢其他行业；不等于马上要跌'}</span>
        )}
        <span className="data-foot">偏{c.style} · 按最近一年每天的涨跌算，说的是过去，不是预测</span>
      </div>
    )
  }
  if (c.type === 'mood') {
    const concepts = (c.concepts ?? []) as { name: string; zt: number; days: number }[]
    return (
      <div className="data-card mood">
        <span className="data-title">情绪复盘 · {String(c.date).slice(5)} 收盘</span>
        <span className="data-say">{c.summary}</span>
        <Gauge label="赚钱效应" value={c.earn} kind="earn" />
        <Gauge label="亏钱效应" value={c.lose} kind="lose" />
        <div className="data-row">
          <span>涨停 <em className="num up">{c.facts.zt}</em></span>
          <span>跌停 <em className="num down">{c.facts.dt}</em></span>
          <span>炸板率 <b className="num">{pct(c.facts.bomb)}</b></span>
          <span>最高 <b className="num">{c.height}</b> 板{c.leaders?.length > 0 && `（${(c.leaders as string[]).join('、')}）`}</span>
        </div>
        {concepts.length > 0 && <span className="data-foot">涨停扎堆的题材：{concepts.map(x => `${x.name} ${x.zt} 只`).join('、')}</span>}
        <Link to="/market" className="data-link">去大盘页看完整复盘</Link>
      </div>
    )
  }
  if (c.type === 'live') {
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 现在的行情</span>
        <div className="data-row">
          <span>现价 <b className="num">{fmtPrice(c.latest)}</b></span>
          {c.change != null && <span>今天 <em className={`num ${trendClass(c.change)}`}>{fmtPct(c.change, 2)}</em></span>}
          {c.high != null && c.low != null && <span>最高 <b className="num">{fmtPrice(c.high)}</b> 最低 <b className="num">{fmtPrice(c.low)}</b></span>}
          {c.amount != null && <span>成交 <b className="num">{fmtBig(c.amount)}</b></span>}
        </div>
        {c.time && <span className="data-foot">报价时间 {String(c.time).slice(5, 16)}</span>}
      </div>
    )
  }
  if (c.type === 'concepts') {
    const tags = c.concepts as string[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 行业和概念</span>
        <span className="data-foot">{c.industry ?? '未分类'}</span>
        {tags.length > 0 && <div className="data-tags">{tags.map(t => <i key={t}>{t}</i>)}{c.total > tags.length && <i>等 {c.total} 个</i>}</div>}
      </div>
    )
  }
  if (c.type === 'flow') {
    const days = c.days as { date: string; net: number }[]
    const max = Math.max(...days.map(d => Math.abs(d.net)), 1)
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 最近 {days.length} 天资金净流入</span>
        <div className="data-flow">
          {days.map(d => (
            <span key={d.date} title={`${d.date} ${(d.net / 1e8).toFixed(2)} 亿`}>
              <i className={d.net >= 0 ? 'up' : 'down'} style={{ height: `${Math.max(8, Math.abs(d.net) / max * 100)}%` }} />
              <small>{d.date.slice(5)}</small>
            </span>
          ))}
        </div>
        <span className="data-foot">合计 <em className={`num ${trendClass(c.net)}`}>{c.net > 0 ? '+' : ''}{(c.net / 1e8).toFixed(2)} 亿</em> · 同花顺口径</span>
      </div>
    )
  }
  if (c.type === 'boards') {
    const up = c.up as { name: string; value: number }[]
    const inflow = c.inflow as { name: string; value: number }[]
    return (
      <div className="data-card">
        <span className="data-title">今天的概念板块{c.time ? ` · ${String(c.time).slice(5, 16)}` : ''}</span>
        {up.length > 0 && <span className="data-foot">涨得最多：{up.map(x => `${x.name} ${fmtPct(x.value, 1)}`).join('、')}</span>}
        {inflow.length > 0 && <span className="data-foot">主力流入最多：{inflow.map(x => `${x.name} ${(x.value / 1e8).toFixed(0)} 亿`).join('、')}</span>}
      </div>
    )
  }
  if (c.type === 'valuation') {
    const rows = [['市盈率', c.pe, c.pe_pos, c.pe_min, c.pe_max], ['市净率', c.pb, c.pb_pos, c.pb_min, c.pb_max]].filter(r => r[1] != null) as [string, number, number, number, number][]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 估值在它自己历史上的位置</span>
        {rows.map(([label, now, pos, lo, hi]) => (
          <div key={label} className="data-val">
            <span>{label} <b className="num">{now.toFixed(1)}</b></span>
            <div className="watch-bar" aria-hidden="true"><i style={{ width: `${pos * 100}%` }} /></div>
            <small>比 {pct(pos)} 的日子高 · 最低 {lo.toFixed(1)} 最高 {hi.toFixed(1)}</small>
          </div>
        ))}
        <span className="data-foot">最近 {c.days} 个交易日</span>
      </div>
    )
  }
  if (c.type === 'news') {
    const items = c.items as { title: string; source: string | null; date: string; url: string | null }[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 最近十天的新闻</span>
        {items.length === 0 ? <span className="data-foot">没有查到和它直接有关的新闻。</span> : (
          <ul className="data-news">
            {items.map(i => (
              <li key={i.title}>
                {i.url ? <a href={i.url} target="_blank" rel="noreferrer">{i.title}</a> : <span>{i.title}</span>}
                <small>{i.date.slice(5)}{i.source ? ` · ${i.source}` : ''}</small>
              </li>
            ))}
          </ul>
        )}
      </div>
    )
  }
  if (c.type === 'lockup') {
    const up = c.upcoming as { date: string; kind: string }[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 限售股解禁</span>
        {up.length === 0 ? <div className="data-row"><span>未来 90 天 <b>没有解禁</b></span></div>
          : <div className="data-row">{up.map(u => <span key={u.date}><b className="num">{u.date}</b> {u.kind}</span>)}</div>}
        {c.last && <span className="data-foot">最近一次：{c.last.date}（{c.last.kind}）</span>}
      </div>
    )
  }
  if (c.type === 'dragon') {
    const seats = (c.seats ?? []) as { seat: string }[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 龙虎榜</span>
        {c.n === 0 ? <span className="data-foot">最近 30 天没有上过龙虎榜。</span> : (
          <>
            <div className="data-row">
              <span>最近 30 天上榜 <b className="num">{c.n}</b> 次</span>
              <span>最近一次 <b className="num">{c.latest}</b></span>
              {c.inst_net != null && <span>机构净买入 <em className={`num ${trendClass(c.inst_net)}`}>{c.inst_net > 0 ? '+' : ''}{(c.inst_net / 1e8).toFixed(2)} 亿</em></span>}
            </div>
            {c.reason && <span className="data-foot">上榜原因：{c.reason}</span>}
            {seats.length > 0 && <span className="data-foot">买得最多的席位：{seats.map(s => s.seat).join('、')}</span>}
          </>
        )}
      </div>
    )
  }
  if (c.type === 'hot') {
    const stocks = c.stocks as { code: string; name: string; reason: string }[]
    return (
      <div className="data-card">
        <span className="data-title">今天的人气股 · {c.date}</span>
        <ul className="data-news">
          {stocks.slice(0, 6).map(s => <li key={s.code}><span><b>{s.name}</b></span><small>{s.reason}</small></li>)}
        </ul>
        {c.themes?.length > 0 && <span className="data-foot">出现最多的题材：{(c.themes as string[]).join('、')}</span>}
      </div>
    )
  }
  if (c.type === 'forecast') {
    const years = c.years as { year: string; eps: number }[]
    return (
      <div className="data-card">
        <span className="data-title">{c.name} · 分析师的盈利预测</span>
        {years.length === 0 ? <span className="data-foot">没有分析师给出预测。</span> : (
          <>
            <div className="data-row">{years.map(y => <span key={y.year}>{y.year} 每股收益 <b className="num">{y.eps.toFixed(2)}</b></span>)}</div>
            <span className="data-foot">{c.forward_pe != null && <>按 {years[0].year} 年预测算，市盈率 {c.forward_pe.toFixed(1)} 倍 · </>}{c.analysts < 3 ? `只有 ${c.analysts} 位分析师在看，参考价值有限` : `至少 ${c.analysts} 位分析师给了预测`}</span>
          </>
        )}
      </div>
    )
  }
  if (c.type === 'market' || c.type === 'overseas') {
    const idx = c.indices as { name: string; change: number }[]
    const stocks = (c.stocks ?? []) as { name: string; change: number }[]
    return (
      <div className="data-card">
        <span className="data-title">{c.type === 'market' ? `今天的 A 股指数 · ${c.time}` : `隔夜美股 · ${String(c.date).slice(5)} 收盘`}</span>
        <div className="data-row">{idx.map(i => <span key={i.name}>{i.name} <em className={`num ${trendClass(i.change)}`}>{fmtPct(i.change, 2)}</em></span>)}</div>
        {stocks.length > 0 && <div className="data-row">{stocks.map(i => <span key={i.name}>{i.name} <em className={`num ${trendClass(i.change)}`}>{fmtPct(i.change, 2)}</em></span>)}</div>}
        {c.small_minus_large != null && Math.abs(c.small_minus_large) >= 0.0005 &&
          <span className="data-foot">{c.small_minus_large > 0 ? '小盘股更强' : '大盘股更强'}：中证1000 比沪深300 {c.small_minus_large > 0 ? '多涨' : '少涨'} {(Math.abs(c.small_minus_large) * 100).toFixed(2)} 个百分点</span>}
      </div>
    )
  }
  if (c.type === 'breadth') {
    return (
      <div className="data-card">
        <span className="data-title">全市场涨跌家数 · {String(c.date).slice(5)}</span>
        <div className="data-breadth" aria-hidden="true"><i className="up" style={{ flex: c.up }} /><i style={{ flex: c.n - c.up - c.down }} /><i className="down" style={{ flex: c.down }} /></div>
        <div className="data-row">
          <span>上涨 <em className="num up">{c.up}</em></span>
          <span>下跌 <em className="num down">{c.down}</em></span>
          <span>涨停 <b className="num">{c.limit_up}</b></span>
          <span>跌停 <b className="num">{c.limit_down}</b></span>
        </div>
        <span className="data-foot">涨幅居中的那只 <em className={`num ${trendClass(c.median)}`}>{fmtPct(c.median, 1)}</em> · 共 {c.n} 只，不含北交所；涨停跌停不算 ST 和新股</span>
      </div>
    )
  }
  return null
}
