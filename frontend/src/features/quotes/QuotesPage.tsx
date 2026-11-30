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
type Tab = 'list' | 'sector' | 'compare' | 'unlock' | 'stats'

/** 香草报价分析：今天哪些票的期权报价不对劲。上面一行是报价日和各家券商，下面用页签分开看：异常名单、按行业、券商对比、解禁、统计与口径。 */
export default function QuotesPage() {
  const [params, setParams] = useSearchParams()
  const date = params.get('date') ?? undefined
  const tab = (params.get('tab') as Tab) || 'list'
  const q = useQuoteDay(date)
  const d = q.data
  const admin = !!useMe().data?.is_admin
  const go = (next: { date?: string; tab?: Tab }) => {
    const p: Record<string, string> = {}
    const dv = next.date ?? date
    const tv = next.tab ?? tab
    if (dv) p.date = dv
    if (tv !== 'list') p.tab = tv
    setParams(p)
  }
  const alerts = (d?.sectors ?? []).flatMap(b => b.sectors.filter(x => x.flags.includes('dropped') || x.flags.includes('raised')).map(x =>
    x.flags.includes('dropped') ? `${b.broker} 撤了${x.sector} ${Math.round(x.dropped_rate * 100)}% 的报价` : `${b.broker} 给${x.sector} ${Math.round(x.raised_rate * 100)}% 的票涨了价`))
  const tabs: { id: Tab; label: string; n?: number }[] = d?.date ? [
    { id: 'list', label: '异常名单', n: new Set(d.anomalies.map(x => x.code)).size },
    { id: 'sector', label: '按行业看', n: alerts.length || undefined },
    { id: 'compare', label: '券商对比' },
    { id: 'unlock', label: '一个月内解禁', n: d.unlocks.length || undefined },
    { id: 'stats', label: '统计与口径' },
  ] : []
  return (
    <div className="picks quotes">
      <SubNav items={PICK_TABS} />
      <header className="qt-head fade-in">
        <div>
          <Link to="/picks" className="back"><ArrowLeft size={14} />策略名单</Link>
          <h1>香草报价分析</h1>
          <p className="muted">几家券商每天的个股、ETF 场外香草看涨期权报价，自动挑出报得不对劲的票。</p>
        </div>
        {d && d.dates.length > 0 && (
          <label className="qt-date">报价日
            <select value={d.date ?? ''} onChange={e => go({ date: e.target.value })} aria-label="选报价日">
              {d.dates.map(x => <option key={x} value={x}>{x}</option>)}
            </select>
          </label>
        )}
      </header>
      {q.isLoading ? <div className="state">读取中…</div>
        : q.isError ? <div className="state error">{q.error.message}</div>
        : d && (
          <>
            {d.date && (
              <div className="qt-brokerline">
                {d.brokers.map(b => <span key={b.broker}><b>{b.broker}</b>{b.codes.toLocaleString()} 只</span>)}
                <span className="muted">共 {d.codes?.toLocaleString()} 只（个股 {d.stocks?.toLocaleString()}、ETF {d.etfs}）</span>
              </div>
            )}
            {admin && <AdminTools d={d} />}
            {!d.date ? <div className="card state">{admin ? '还没有报价。展开上面的“上传与取数”传一份。' : '还没有报价。'}</div> : (
              <>
                {alerts.length > 0 && tab !== 'sector' && (
                  <button className="qt-alert" onClick={() => go({ tab: 'sector' })}>
                    <b>行业提示</b><span>{alerts.slice(0, 3).join('；')}{alerts.length > 3 ? ` 等 ${alerts.length} 条` : ''}</span><ArrowRight size={14} />
                  </button>
                )}
                <nav className="seg qt-tabs" role="tablist">
                  {tabs.map(t => <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => go({ tab: t.id })}>{t.label}{t.n ? <i>{t.n.toLocaleString()}</i> : null}</button>)}
                </nav>
                {tab === 'list' && <Anomalies d={d} />}
                {tab === 'sector' && <SectorMoves d={d} />}
                {tab === 'compare' && <BrokerCompare d={d} />}
                {tab === 'unlock' && <Unlocks d={d} admin={admin} />}
                {tab === 'stats' && <Stats d={d} />}
              </>
            )}
          </>
        )}
    </div>
  )
}

/** 上传、取数、删掉传错的一份：只有管理员看得到（接口也只让管理员用）。默认收起。 */
function AdminTools({ d }: { d: QuoteDay }) {
  const qc = useQueryClient()
  const uploads = useQuoteUploads()
  const known = [...new Set((uploads.data?.items ?? []).filter(u => u.source === 'excel').map(u => u.broker))]
  async function remove(date: string, b: string) {
    if (!window.confirm(`删掉 ${b} ${date} 这份报价？删了要重新上传才能恢复。`)) return
    await removeQuoteDay(date, b)
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }
  return (
    <details className="card qt-admin" open={!d.date}>
      <summary>上传与取数<span className="tag plain">管理员</span><Link to="/admin/quotes" className="qt-open" onClick={e => e.stopPropagation()}>管理后台<ArrowRight size={13} /></Link></summary>
      {d.brokers.length > 0 && (
        <ul className="qt-brokers">
          {d.brokers.map(b => (
            <li key={b.broker}>
              <b>{b.broker}</b><span className="tag plain">{b.source === 'feishu' ? '飞书自动' : 'Excel'}</span>
              <span>{b.codes.toLocaleString()} 只 · {b.count.toLocaleString()} 条</span>
              <span className="muted">{b.prev_date ? `上一份 ${b.prev_date.slice(5)}` : '第一份，没有可比的'}</span>
              <button className="icon-btn" title="删掉这份" onClick={() => remove(d.date!, b.broker)}><Trash2 size={14} /></button>
            </li>
          ))}
        </ul>
      )}
      <div className="qt-src-grid">
        <QuoteUpload known={known} />
        <QuoteJobs />
      </div>
    </details>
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
  const pick = (f: typeof filter) => { setFilter(f); setShown(PAGE) }
  const hasSince = rows.some(r => r.since)

  async function setMark(code: string, tag: QuoteMarkTag | '', mine: QuoteMark | undefined) {
    if (!tag) await unmarkQuote(d.date!, code)
    else await markQuote({ date: d.date!, code, tag, note: mine?.note })
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }

  return (
    <section className="card qt-list">
      <div className="qt-chips" role="tablist" aria-label="按类型筛">
        <button aria-pressed={filter === 'all'} onClick={() => pick('all')}>全部<i>{rows.length}</i></button>
        {types.filter(t => d.counts[t]).map(t => (
          <button key={t} aria-pressed={filter === t} onClick={() => pick(t)}>{d.types[t].replace('报价', '').replace('券商', '')}<i>{d.counts[t]}</i></button>
        ))}
        <button aria-pressed={filter === 'marked'} onClick={() => pick('marked')}>我标记的<i>{rows.filter(r => marks.has(r.code)).length}</i></button>
      </div>
      <div className="table-wrap">
        <table className="qt-table">
          <thead><tr><th>票</th><th>哪里不对劲</th>{hasSince && <th className="num">报价日到现在</th>}<th className="num">标记</th></tr></thead>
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
                      <div key={a.type + (a.broker ?? '')}><span className={`qt-tag qt-t-${a.type}`}>{a.label.replace('报价', '').replace('券商', '')}</span><span>{a.text}</span></div>
                    ))}
                  </td>
                  {hasSince && <td className={`num ${trendClass(r.since?.ret)}`}>{r.since ? <>{fmtPct(r.since.ret, 1)}<small>{r.since.days} 个交易日</small></> : <span className="muted">—</span>}</td>}
                  <td className="qt-marks">
                    <select className={`qt-mark-sel ${mine ? 'on' : ''}`} value={mine?.tag ?? ''} aria-label="标记"
                            onChange={e => setMark(r.code, e.target.value as QuoteMarkTag | '', mine)}>
                      <option value="">{mine ? '取消标记' : '标记'}</option>
                      {QUOTE_MARK_TAGS.map(t => <option key={t} value={t}>{t}</option>)}
                    </select>
                    {others.length > 0 && <small className="muted">{others.map(m => `${m.username}：${m.tag}`).join('，')}</small>}
                    {mine?.note && <small className="muted">备注：{mine.note}</small>}
                  </td>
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
      <Basics />
      {!p ? <PlainRules /> : (
      <section className="card qt-rules">
        <h2 className="card-title">怎么挑的</h2>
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

/** 几个基本词和算法：平值、期权费、两种波动率怎么算。和 analysis.py 的 atm_iv / implied_vol / realized_vols / best_price 对应。 */
function Basics() {
  return (
    <section className="card qt-rules">
      <h2 className="card-title">几个词是什么意思、怎么算的</h2>
      <ul className="small">
        <li><b>平值</b>：行权价等于买入当天的股价（报价表里的“100%”）。到期时股价涨了多少，就赚多少；没涨就只亏期权费。下面的比较默认都用平值报价，因为各家都报、最好比。</li>
        <li><b>期权费</b>：买这份期权要付的钱，占名义本金的百分比。比如 3 个月平值报 8%，买 100 万名义本金要付 8 万。</li>
        <li><b>报价折合的波动率（隐含波动率）</b>：期权费越贵，说明券商认为这只票接下来波动越大。用标准的期权定价公式（Black-Scholes，利率和分红按 0 算）把期权费倒推回去，得到一个年化波动率，就是券商报价里“隐含”的波动预期。平值时公式可以直接解：期权费 = 2N(σ√T / 2) − 1，T 是期限（年）。</li>
        <li><b>实际波动（历史波动率）</b>：这只票过去一段时间真实的波动有多大。用复权后的日收盘价算每天的对数涨跌幅，取标准差，再乘 √252 换成年化。看多久的历史跟期限对上：1 个月看近 20 个交易日，3 个月看近 60 个，6 个月看近 120 个，12 个月看近 250 个；数据不到八成的不算。</li>
        <li><b>两者之比</b>：报价折合的波动率 ÷ 实际波动。等于 1 说明券商按这只票过去的波动来定价；大于 1 是报得比历史波动贵（券商可能觉得后面会更颠簸，或者就是加了价），小于 1 是报得便宜。图里和“偏便宜 / 偏贵”用的就是这个比值。</li>
        <li><b>用哪家的报价</b>：同一只票几家都报时，取最便宜的那家（保底价除外），因为去询价时能拿到的就是最低价。</li>
        <li><b>ETF</b>：实际波动用 ETF 自己的日线算，口径和个股一样。</li>
      </ul>
    </section>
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
