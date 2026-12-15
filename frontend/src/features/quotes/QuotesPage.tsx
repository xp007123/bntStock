import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowRight, Trash2 } from 'lucide-react'
import { type QuoteAnomaly, type QuoteAnomalyType, type QuoteDay, removeQuoteDay, useMe, useQuoteDay, useQuoteUploads } from '../../api/client'
import SubNav, { PICK_TABS } from '../../components/SubNav'
import DatePicker from '../../components/DatePicker'
import { displayCode, fmtPct, trendClass } from '../../lib/format'
import { LevelTrend, RatioHist } from './QuoteCharts'
import { QuoteJobs, QuoteUpload } from './QuoteUpload'
import { BrokerCompare, SectorMoves, Unlocks } from './QuoteInsights'
import Signals, { MarkCell, useMarksByCode } from './QuoteSignals'
import '../picks/picks.css'
import './quotes.css'

const PAGE = 60
type Tab = 'list' | 'other' | 'sector' | 'compare' | 'unlock' | 'stats'

/** 香草报价分析：今天哪些票的期权费被单独涨了价。上面一行是报价日和各家券商，下面用页签分开看：期权费异动（三档）、其他观察、按行业、券商对比、解禁、统计与口径。 */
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
    { id: 'list', label: '期权费异动', n: d.signals.length || undefined },
    { id: 'other', label: '其他观察', n: new Set(d.anomalies.map(x => x.code)).size },
    { id: 'sector', label: '按行业看', n: alerts.length || undefined },
    { id: 'compare', label: '券商对比' },
    { id: 'unlock', label: '一个月内解禁', n: d.unlocks.length || undefined },
    { id: 'stats', label: '统计与口径' },
  ] : []
  return (
    <div className={`picks quotes${q.isPlaceholderData ? ' qt-loading' : ''}`}>
      <SubNav items={PICK_TABS} />
      <header className="qt-head fade-in">
        <div>
          <Link to="/picks" className="back"><ArrowLeft size={14} />策略名单</Link>
          <h1>香草报价分析</h1>
          <p className="muted">几家券商每天的个股、ETF 场外香草看涨期权报价，自动找出期权费被单独涨价的票。</p>
        </div>
        {d && d.dates.length > 0 && (
          <DatePicker label="报价日" value={date && d.dates.includes(date) ? date : d.date} days={d.dates} busy={q.isPlaceholderData} onChange={v => go({ date: v })} />
        )}
      </header>
      {q.isPlaceholderData ? <div className="qt-wait">正在读取 {date} 的数据（这一天第一次打开要算十几秒，下面暂时还是之前那天的）…</div>
        : d?.refreshing && <div className="qt-wait">有新数据进来了，正在后台重算；下面先显示上一次的结果，算完自动换上。</div>}
      {q.isLoading ? <div className="state">读取中（第一次要算十几秒）…</div>
        : q.isError ? <div className="state error">{q.error.message}</div>
        : d && (
          <>
            {d.date && (
              <div className="qt-brokerline">
                {d.brokers.map(b => <span key={b.broker}><b>{b.broker}</b>{b.codes.toLocaleString()} 只{b.unchanged && <i className="qt-stale">和上一份一样</i>}</span>)}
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
                {tab === 'list' && <Signals d={d} />}
                {tab === 'other' && <Anomalies d={d} />}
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
              <span className="muted">{b.prev_date ? `上一份 ${b.prev_date.slice(5)}` : '第一份，没有可比的'} · {b.quota ? '有额度表' : '没传额度表'}</span>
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
  const [filter, setFilter] = useState<QuoteAnomalyType | 'marked' | 'all'>('all')
  const [shown, setShown] = useState(PAGE)
  const marks = useMarksByCode(d.marks)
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

  return (
    <section className="card qt-list">
      <p className="small muted qt-other-lead">这里是报价里其他值得留意的地方：和这家平时比偏便宜 / 偏贵、几家报得差很多、近月特别贵、停报新报等。不算“期权费异动”，只作参考。</p>
      <div className="qt-chips" role="tablist" aria-label="按类型筛">
        <button aria-pressed={filter === 'all'} onClick={() => pick('all')}>全部<i>{rows.length}</i></button>
        {types.filter(t => d.counts[t]).map(t => (
          <button key={t} aria-pressed={filter === t} onClick={() => pick(t)}>{d.types[t].replace('报价', '').replace('券商', '')}<i>{d.counts[t]}</i></button>
        ))}
        <button aria-pressed={filter === 'marked'} onClick={() => pick('marked')}>我标记的<i>{rows.filter(r => marks.has(r.code)).length}</i></button>
      </div>
      <div className="table-wrap">
        <table className="qt-table">
          <thead><tr><th>票</th><th>哪里值得留意</th>{hasSince && <th className="num">报价日到现在</th>}<th className="num">标记</th></tr></thead>
          <tbody>
            {list.slice(0, shown).map(r => {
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
                  <MarkCell date={d.date!} code={r.code} marks={marks.get(r.code) ?? []} />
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
const pp = (v: number) => +(v * 100).toFixed(2)
const pct = (v: number) => `${Math.round(v * 100)}%`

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
          {s.ratio_hist.length ? <RatioHist hist={s.ratio_hist} /> : <div className="state">没有行情可比</div>}
          <p className="small muted">
            中位数 {s.median_ratio?.toFixed(2) ?? '—'} 倍：券商卖期权要算上对冲成本和利润，报价折合的波动率一般都比实际波动高，而且各家高得不一样。
            所以“偏便宜 / 偏贵”不拿 1 当标准，而是和这家券商自己的一般水平比。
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
        <h2 className="card-title">期权费异动的票后来怎么样了<span className="muted">报价日收盘到现在最新收盘</span></h2>
        {s.since_by_level.length ? (
          <table className="qt-table compact">
            <thead><tr><th>档</th><th className="num">只数</th><th className="num">平均涨跌</th><th className="num">涨的占比</th></tr></thead>
            <tbody>{s.since_by_level.map(x => (
              <tr key={x.level}><td><span className={`qt-tag qt-t-${x.level}`}>{x.label}</span></td><td className="num">{x.n}</td>
                <td className={`num ${trendClass(x.mean)}`}>{fmtPct(x.mean, 2)}</td><td className="num">{Math.round(x.up * 100)}%</td></tr>
            ))}</tbody>
          </table>
        ) : <div className="state">{d.signals.length ? '这一天之后还没有新的行情，过几个交易日再看。' : '这一天没有异动的票。'}</div>}
        <p className="small muted">“期权费被单独涨价，是不是有人在提前买”现在还只是猜想。攒一两个月，看三档各自后来的涨跌，才知道准不准。</p>
      </section>
      <section className="card">
        <h2 className="card-title">其他观察标出来之后怎么样了<span className="muted">报价日收盘到现在最新收盘</span></h2>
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
      {!p ? <PlainRules /> : (<>
      <section className="card qt-rules">
        <h2 className="card-title">期权费异动怎么分档</h2>
        <ul className="small">
          <li><b>先扣掉整体调价</b>：同一家券商，今天的平值期权费（1 个月、3 个月）和它上一份比。先算这家当天整体涨跌了多少（所有票变动的中间值），扣掉以后，看这只票<b>多涨</b>了多少。个股和 ETF 分开算。</li>
          <li><b>观察</b>：有一家多涨了 {pp(p.sig_obs[0])} 个百分点以上，且相对多涨 {pct(p.sig_obs[1])} 以上；或者有一家把这只票的额度调小了。</li>
          <li><b>额度怎么算</b>：用券商每天给的额度表。同一家券商、同一只票，额度比它上一份小就算“调小”；这只票不在额度表里，算没有额度。这家要连着两份都有额度表才比。</li>
          <li><b>关注</b>：两家以上同时多涨 {pp(p.sig_watch[0])} 个百分点以上、相对 {pct(p.sig_watch[1])} 以上；或者两家多涨 {pp(p.sig_high[0])} 个百分点以上（相对 {pct(p.sig_high[1])} 以上）且有一家额度调小；或者两家额度都调小。</li>
          <li><b>高置信</b>：三家以上同时多涨 {pp(p.sig_high[0])} 个百分点以上、相对 {pct(p.sig_high[1])} 以上；或者已经到“关注”，并且最近 {p.sig_days} 个报价日里至少两天出现（连着出现，或者这次涨得比之前更多）。</li>
          <li><b>不逐只定级的情况</b>：一家券商当天有 {pct(p.sig_sys)} 以上的票都够得上最低一档，算这家整体收紧；一家的报价和上一份完全一样，算没更新。这两种当天都不参与。</li>
          <li><b>降一档（不排除）</b>：近 20 天的波动 ÷ 近 60 天的波动不在 {p.rv_state[0]}–{p.rv_state[1]} 之间（波动本身在变，期权费跟着变不奇怪）；最近一个交易日涨跌超过 {pct(p.spot_ret)}，或成交量超过 20 日均量的 {p.spot_vol} 倍；一个月内有解禁，或近 7 天有业绩、重组、增减持这类公告；这家把各个期限一起上调（像整体重新定价）；所在行业这家当天普遍涨价。有其中任何一条就降一档，“观察”不再往下降，只标出来。</li>
          <li><b>门槛是临时的</b>：这些数是按头几天的报价定的，攒两周以后会再校准。</li>
        </ul>
      </section>
      <section className="card qt-rules">
        <h2 className="card-title">“其他观察”怎么挑的</h2>
        <ul className="small">
          <li><b>报价偏便宜 / 偏贵</b>：把平值期权费折成年化波动率，除以这只票近期的实际波动（3 个月对近 60 天，没有 3 个月就看 1 个月对近 20 天），得到一个倍数。再除以这家券商所有票的一般倍数（中间值），也就是和这家自己平时比。几家都报时取扣完后最便宜的那家：≤ {p.cheap} 算偏便宜，≥ {p.rich} 算偏贵。</li>
          <li><b>比上次涨价 / 降价</b>：同一家券商和它上一份比，1 个月或 3 个月平值期权费变了 {Math.round(p.jump_rel * 100)}% 以上，且至少 {(p.jump_abs * 100).toFixed(1)} 个百分点。</li>
          <li><b>换了一档</b>：有的券商按档报价（很多票的报价完全一样，一档至少 {p.tier_min} 只）。同一家券商把这只票从一档换到另一档。已经算涨价 / 降价的不重复，贴着保底价的不算。</li>
          <li><b>券商报价分歧</b>：先扣掉各家平时的贵贱再比。每家的报价和各家中间价比，一般贵多少（按期限、再按价位从低到高分 {p.segments} 段分别算，因为各家定价的坡度不一样；和别家共同报价不到 {p.level_min} 只的不扣）。扣完以后，同一只票同一期限高的还是低的 {p.split_ratio} 倍以上，且原始报价至少差 {(p.split_abs * 100).toFixed(0)} 个百分点。三家以上时会指出哪家偏得最多。</li>
          <li><b>近月特别贵</b>：同一家券商，这只票 1 个月和 3 个月平值报价折合的波动率之比，是这家当天一般水平的 {p.near_ratio} 倍以上，说明券商给最近一个月单独加了价。查过事件的话，后面会写一个月内有没有解禁、近 30 天有什么公告。</li>
          <li><b>报价自相矛盾</b>：同一家券商、同一只票，期限更长反而更便宜，或者行权价更高反而更贵，且差了 {(p.odd_abs * 100).toFixed(1)} 个百分点以上。可能是录错，也可能是可以捡的便宜。</li>
          <li><b>停报 / 新报</b>：同一家券商，上一份报了这份没报，或者反过来。整片行业的停报和涨价看上面“按行业看”。</li>
          <li><b>保底价不算</b>：同一家券商一大批票（≥ {p.floor_min} 只）报同一个最低价，是券商定的下限，不说明这只票便宜，不参与偏便宜 / 偏贵。这一天有 {d.floor_rows?.toLocaleString()} 条这样的报价。</li>
        </ul>
      </section>
      </>)}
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
        <li><b>为什么能直接代进公式</b>：期权费已经是“除以股价”以后的比例。券商报的是占名义本金的百分比，名义本金按签约时的股价算，所以它就是定价公式里的“期权价格 ÷ 股价”，可以直接代进去。</li>
        <li><b>报价折合的波动率</b>：期权费越贵，折出来的波动率越高。用标准的期权定价公式（Black-Scholes，利率和分红按 0 算）把期权费倒推回去，得到一个年化波动率。平值时公式可以直接解：期权费 = 2N(σ√T / 2) − 1，T 是期限（年）。<b>它不是券商自己用的隐含波动率</b>——各家的利率、分红、对冲成本假设都不一样，也不公开。这里只是用同一套假设把所有报价换算到同一把尺子上，方便横向比。</li>
        <li><b>实际波动（历史波动率）</b>：这只票过去一段时间真实的波动有多大。用复权后的日收盘价算每天的对数涨跌幅，取标准差，再乘 √252 换成年化。看多久的历史跟期限对上：1 个月看近 20 个交易日，3 个月看近 60 个，6 个月看近 120 个，12 个月看近 250 个；数据不到八成的不算。</li>
        <li><b>两者之比</b>：报价折合的波动率 ÷ 实际波动。券商报价一般都比实际波动高两成左右，各家还不一样，所以这个比值不直接拿来判断贵不贵，而是再和这家券商自己的一般水平比。</li>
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
        <li><b>报价偏便宜 / 偏贵</b>：把期权费折算成波动率，和这只票近期实际的波动比，再和这家券商自己平时的水平比。明显更低是偏便宜，明显更高是偏贵。</li>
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
