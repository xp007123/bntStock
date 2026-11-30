import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Trash2 } from 'lucide-react'
import {
  markQuote, QUOTE_MARK_TAGS, type QuoteAnomaly, type QuoteAnomalyType, type QuoteDay, type QuoteMark, type QuoteMarkTag,
  removeQuoteDay, unmarkQuote, useMe, useQuoteDay, useQuoteUploads,
} from '../../api/client'
import SubNav, { PICK_TABS } from '../../components/SubNav'
import { displayCode, fmtPct, trendClass } from '../../lib/format'
import { LevelTrend, RatioHist } from './QuoteCharts'
import { QuoteJobs, QuoteUpload } from './QuoteUpload'
import { BrokerCompare, SectorMoves, Unlocks } from './QuoteInsights'
import '../picks/picks.css'
import './quotes.css'

const PAGE = 60

/** 香草报价分析：今天哪些票的期权报价不对劲。按票列出，能筛、能标记、能点进去看详情。上传和管理只有管理员看得到。 */
export default function QuotesPage() {
  const [params, setParams] = useSearchParams()
  const date = params.get('date') ?? undefined
  const q = useQuoteDay(date)
  const d = q.data
  const admin = !!useMe().data?.is_admin
  return (
    <div className="picks quotes">
      <SubNav items={PICK_TABS} />
      <Link to="/picks" className="back"><ArrowLeft size={14} />策略名单</Link>
      <header className="page-head fade-in">
        <h1>香草报价分析</h1>
        <p className="muted">几家券商每天的个股、ETF 场外香草看涨期权报价。系统自动挑出报得不对劲的票，你可以标记，也可以点进去看各家报价、历史和公告。</p>
      </header>
      {q.isLoading ? <div className="state">读取中…</div>
        : q.isError ? <div className="state error">{q.error.message}</div>
        : d && (
          <>
            <Sources d={d} admin={admin} onDate={v => setParams(v ? { date: v } : {})} />
            {d.date ? <><SectorMoves d={d} /><BrokerCompare d={d} /><Anomalies d={d} /><Unlocks d={d} admin={admin} /><Stats d={d} /></>
              : <div className="card state">{admin ? '还没有报价。上传一份 Excel，或者点“现在读飞书”。' : '还没有报价。'}</div>}
          </>
        )}
    </div>
  )
}

// ---------------------------------------------------------------- 数据从哪来
function Sources({ d, admin, onDate }: { d: QuoteDay; admin: boolean; onDate: (v: string) => void }) {
  const qc = useQueryClient()
  async function remove(date: string, b: string) {
    if (!window.confirm(`删掉 ${b} ${date} 这份报价？删了要重新上传才能恢复。`)) return
    await removeQuoteDay(date, b)
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }
  return (
    <section className="card qt-sources">
      <div className="qt-src-head">
        <h2 className="card-title">报价日</h2>
        {d.dates.length > 0 && (
          <select value={d.date ?? ''} onChange={e => onDate(e.target.value)} aria-label="选报价日">
            {d.dates.map(x => <option key={x} value={x}>{x}</option>)}
          </select>
        )}
        {d.date && <span className="muted">{d.codes?.toLocaleString()} 只票（个股 {d.stocks}、ETF {d.etfs}）</span>}
        {admin && <Link to="/admin/quotes" className="qt-open qt-src-admin">每天上传在管理后台<ArrowRight size={13} /></Link>}
      </div>
      {d.brokers.length > 0 && (
        <ul className="qt-brokers">
          {d.brokers.map(b => (
            <li key={b.broker}>
              <b>{b.broker}</b>{admin && <span className="tag plain">{b.source === 'feishu' ? '飞书自动' : 'Excel'}</span>}
              <span>{b.codes.toLocaleString()} 只 · {b.count.toLocaleString()} 条</span>
              <span className="muted">{b.prev_date ? `上一份 ${b.prev_date.slice(5)}` : '第一份，没有可比的'}</span>
              {admin && <button className="icon-btn" title="删掉这份" onClick={() => remove(d.date!, b.broker)}><Trash2 size={14} /></button>}
            </li>
          ))}
        </ul>
      )}
      {admin && <AdminTools />}
    </section>
  )
}

/** 上传和自动取数：只有管理员看得到（接口也只让管理员用）。 */
function AdminTools() {
  const uploads = useQuoteUploads()
  const known = [...new Set((uploads.data?.items ?? []).filter(u => u.source === 'excel').map(u => u.broker))]
  return (
    <div className="qt-src-grid">
      <QuoteUpload known={known} />
      <QuoteJobs />
    </div>
  )
}

// ---------------------------------------------------------------- 异常名单（按票合并）
type Row = { code: string; name: string | null; kind: string | null; items: QuoteAnomaly[]; since: QuoteAnomaly['since'] }

function Anomalies({ d }: { d: QuoteDay }) {
  const me = useMe()
  const qc = useQueryClient()
  const [filter, setFilter] = useState<QuoteAnomalyType | 'marked' | 'all'>('all')
  const [shown, setShown] = useState(PAGE)
  const marks = useMemo(() => {
    const m = new Map<string, QuoteMark[]>()
    d.marks.forEach(x => m.set(x.code, [...(m.get(x.code) ?? []), x]))
    return m
  }, [d.marks])
  const rows = useMemo(() => {
    const byCode = new Map<string, Row>()
    d.anomalies.forEach(a => {
      const r = byCode.get(a.code) ?? { code: a.code, name: a.name, kind: a.kind, items: [], since: a.since }
      r.items.push(a)
      byCode.set(a.code, r)
    })
    return [...byCode.values()]
  }, [d.anomalies])
  const list = filter === 'all' ? rows : filter === 'marked' ? rows.filter(r => marks.has(r.code)) : rows.filter(r => r.items.some(a => a.type === filter))
  const types = Object.keys(d.types) as QuoteAnomalyType[]

  async function toggle(code: string, tag: QuoteMarkTag, mine: QuoteMark | undefined) {
    if (mine?.tag === tag) await unmarkQuote(d.date!, code)
    else await markQuote({ date: d.date!, code, tag, note: mine?.note })
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }

  return (
    <section className="card qt-list">
      <div className="qt-list-head">
        <h2 className="card-title">{rows.length} 只票有异常</h2>
        <div className="seg" role="tablist">
          <button aria-pressed={filter === 'all'} onClick={() => { setFilter('all'); setShown(PAGE) }}>全部</button>
          {types.filter(t => d.counts[t]).map(t => (
            <button key={t} aria-pressed={filter === t} onClick={() => { setFilter(t); setShown(PAGE) }}>{d.types[t]} {d.counts[t]}</button>
          ))}
          <button aria-pressed={filter === 'marked'} onClick={() => { setFilter('marked'); setShown(PAGE) }}>已标记 {rows.filter(r => marks.has(r.code)).length}</button>
        </div>
      </div>
      <div className="table-wrap">
        <table className="qt-table">
          <thead><tr><th>票</th><th>哪里不对劲</th><th className="num">报价日到现在</th><th>标记</th><th /></tr></thead>
          <tbody>
            {list.slice(0, shown).map(r => {
              const ms = marks.get(r.code) ?? []
              const mine = ms.find(m => m.user_id === me.data?.id)
              const others = ms.filter(m => m.user_id !== me.data?.id)
              return (
                <tr key={r.code}>
                  <td className="qt-name">
                    <Link to={`/picks/quotes/${r.code}?date=${d.date}`}><b>{r.name ?? displayCode(r.code)}</b></Link>
                    <small>{displayCode(r.code)}{r.kind === 'etf' ? ' · ETF' : ''}</small>
                  </td>
                  <td className="qt-why">
                    {r.items.map(a => (
                      <div key={a.type + (a.broker ?? '')}><span className={`qt-tag qt-t-${a.type}`}>{a.label}</span><span>{a.text}</span></div>
                    ))}
                  </td>
                  <td className={`num ${trendClass(r.since?.ret)}`}>{r.since ? <>{fmtPct(r.since.ret, 1)}<small>{r.since.days} 个交易日</small></> : <span className="muted">—</span>}</td>
                  <td className="qt-marks">
                    <div className="qt-mark-btns">
                      {QUOTE_MARK_TAGS.map(t => (
                        <button key={t} aria-pressed={mine?.tag === t} className={`qt-mark qt-m-${t}`} onClick={() => toggle(r.code, t, mine)}>{t}</button>
                      ))}
                    </div>
                    {others.length > 0 && <small className="muted">{others.map(m => `${m.username}：${m.tag}`).join('，')}</small>}
                    {mine?.note && <small className="muted">备注：{mine.note}</small>}
                  </td>
                  <td><Link to={`/picks/quotes/${r.code}?date=${d.date}`} className="qt-open">展开<ArrowRight size={13} /></Link></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {list.length === 0 && <div className="state">这一类没有。</div>}
      {list.length > shown && <button className="btn qt-more" onClick={() => setShown(s => s + PAGE)}>再显示 {Math.min(PAGE, list.length - shown)} 只（共 {list.length}）</button>}
    </section>
  )
}

// ---------------------------------------------------------------- 统计
function Stats({ d }: { d: QuoteDay }) {
  const [tenor, setTenor] = useState<'m1' | 'm3'>('m3')
  const s = d.stats
  if (!s) return null
  const p = d.params
  return (
    <>
      <section className="qt-stats-grid">
        <div className="card">
          <h2 className="card-title">报价折合的波动率 ÷ 实际波动<span className="muted">个股 · 3 个月平值 · 各家最低价</span></h2>
          {s.ratio_hist.length ? <RatioHist hist={s.ratio_hist} cheap={p?.cheap} rich={p?.rich} /> : <div className="state">没有行情可比</div>}
          <p className="small muted">
            中位数 {s.median_ratio?.toFixed(2) ?? '—'} 倍：大于 1 说明券商报得比这些票近期的实际波动贵，小于 1 是便宜。
            {p && <> 蓝色是“偏便宜”（≤ {p.cheap}），紫色是“偏贵”（≥ {p.rich}）。</>}
            {d.rv_asof && <> 实际波动用 {d.rv_asof} 及之前的日线算。</>}
          </p>
        </div>
        <div className="card">
          <h2 className="card-title">
            整体贵贱走势<span className="muted">各家券商个股平值期权费的中位数</span>
            <span className="seg qt-seg-sm">
              <button aria-pressed={tenor === 'm1'} onClick={() => setTenor('m1')}>1 个月</button>
              <button aria-pressed={tenor === 'm3'} onClick={() => setTenor('m3')}>3 个月</button>
            </span>
          </h2>
          {s.level.length ? <LevelTrend level={s.level} tenor={tenor} /> : <div className="state">报价攒几天就有走势了</div>}
          <p className="small muted">只有一天的报价时只是一个点；攒得越久越能看出券商整体在涨价还是降价。</p>
        </div>
      </section>
      <section className="card">
        <h2 className="card-title">标出来之后怎么样了<span className="muted">报价日收盘到现在最新收盘</span></h2>
        {s.since_by_type.length ? (
          <table className="qt-table compact">
            <thead><tr><th>异常</th><th className="num">只数</th><th className="num">平均涨跌</th><th className="num">涨的占比</th></tr></thead>
            <tbody>{s.since_by_type.map(x => (
              <tr key={x.type}><td><span className={`qt-tag qt-t-${x.type}`}>{x.label}</span></td><td className="num">{x.n}</td>
                <td className={`num ${trendClass(x.mean)}`}>{fmtPct(x.mean, 2)}</td><td className="num">{Math.round(x.up * 100)}%</td></tr>
            ))}</tbody>
          </table>
        ) : <div className="state">这一天之后还没有新的行情，过几个交易日再看。</div>}
        <p className="small muted">只看这一天标出来的票。想知道哪种异常有用，要攒多天一起看，一天的结果说明不了什么。</p>
      </section>
      {!p ? <PlainRules /> : (
      <section className="card qt-rules">
        <h2 className="card-title">怎么挑的<span className="muted">具体门槛只有管理员看得到</span></h2>
        <ul className="small">
          <li><b>报价偏便宜 / 偏贵</b>：把平值期权费当成期权价格，反推出报价折合的年化波动率，和这只票近期的实际波动比（3 个月对近 60 天，没有 3 个月就看 1 个月对近 20 天）。取几家里最便宜的那个报价，≤ {p.cheap} 倍算偏便宜，≥ {p.rich} 倍算偏贵。</li>
          <li><b>比上次涨价 / 降价</b>：同一家券商和它上一份比，1 个月或 3 个月平值期权费变了 {Math.round(p.jump_rel * 100)}% 以上，且至少 {(p.jump_abs * 100).toFixed(1)} 个百分点。</li>
          <li><b>换了一档</b>：有的券商按档报价（很多票的报价完全一样，一档至少 {p.tier_min} 只）。同一家券商把这只票从一档换到另一档。已经算涨价 / 降价的不重复，贴着保底价的不算。</li>
          <li><b>券商报价分歧</b>：先扣掉各家平时的贵贱再比。每家的报价和各家中间价比，一般贵多少（按期限、再按价位从低到高分 {p.segments} 段分别算，因为各家定价的坡度不一样；和别家共同报价不到 {p.level_min} 只的不扣）。扣完以后，同一只票同一期限高的还是低的 {p.split_ratio} 倍以上，且原始报价至少差 {(p.split_abs * 100).toFixed(0)} 个百分点。三家以上时会指出哪家偏得最多。</li>
          <li><b>近月特别贵</b>：同一家券商，这只票 1 个月和 3 个月平值报价折合的波动率之比，是这家当天一般水平的 {p.near_ratio} 倍以上，说明券商给最近一个月单独加了价。查过事件的话，后面会写一个月内有没有解禁、近 30 天有什么公告。</li>
          <li><b>报价自相矛盾</b>：同一家券商、同一只票，期限更长反而更便宜，或者行权价更高反而更贵，且差了 {(p.odd_abs * 100).toFixed(1)} 个百分点以上。可能是录错，也可能是可以捡的便宜。</li>
          <li><b>停报 / 新报</b>：同一家券商，上一份报了这份没报，或者反过来。整片行业的停报和涨价看上面“按行业看”。</li>
          <li><b>保底价不算</b>：同一家券商一大批票（≥ {p.floor_min} 只）报同一个最低价，是券商定的下限，不说明这只票便宜，不参与偏便宜 / 偏贵。这一天有 {d.floor_rows?.toLocaleString()} 条这样的报价。</li>
        </ul>
      </section>
      )}
    </>
  )
}

/** 给用户看的说明：每个标签是什么意思，不写具体门槛。 */
function PlainRules() {
  return (
    <section className="card qt-rules">
      <h2 className="card-title">这些标签是什么意思</h2>
      <ul className="small">
        <li><b>报价偏便宜 / 偏贵</b>：把期权费折算成“券商认为这只票会有多大波动”，和它近期实际的波动比。明显更低是偏便宜，明显更高是偏贵。</li>
        <li><b>比上次涨价 / 降价、换了一档</b>：同一家券商，和它上一份报价比，这只票的期权费变了不少。</li>
        <li><b>券商报价分歧</b>：几家券商对同一只票报得差很多。比之前已经扣掉了“这家平时就比别家贵一点”的部分。</li>
        <li><b>近月特别贵</b>：1 个月的报价相对 3 个月贵得反常，说明券商给最近一个月单独加了价，可能近期有事。</li>
        <li><b>报价自相矛盾</b>：同一家券商的报价里，期限更长反而更便宜，或者行权价更高反而更贵。</li>
        <li><b>停报 / 新报</b>：同一家券商上一份还报、这一份不报了，或者反过来。</li>
        <li>有些票报的是券商统一的最低价（保底价），不代表这只票便宜，不参与偏便宜 / 偏贵。</li>
      </ul>
      <p className="small muted">这些是对报价的统计观察，不构成买卖建议。</p>
    </section>
  )
}
