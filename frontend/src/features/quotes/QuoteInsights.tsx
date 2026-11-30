import { Link } from 'react-router-dom'
import type { QuoteDay } from '../../api/client'
import { displayCode } from '../../lib/format'
import './quotes.css'

const pct0 = (v: number) => `${Math.round(v * 100)}%`
/** 1.08 → “贵 8%”，0.95 → “便宜 5%” */
const dear = (v: number | null | undefined) =>
  v == null ? '—' : Math.abs(v - 1) < 0.005 ? '持平' : v > 1 ? `贵 ${Math.round((v - 1) * 100)}%` : `便宜 ${Math.round((1 - v) * 100)}%`

/** 券商对比：每家一行。整体贵贱（相对各家中间价）、定价的坡度、谁最便宜、自相矛盾的报价有几只。 */
export function BrokerCompare({ d }: { d: QuoteDay }) {
  if (d.compare.length < 2) return null
  const tenors = [...new Set(d.compare.flatMap(c => c.levels.map(l => l.tenor)))].sort((a, b) => a - b)
  return (
    <section className="card">
      <h2 className="card-title">券商对比<span className="muted">{d.date} · 平值报价，保底价除外</span></h2>
      <div className="table-wrap">
        <table className="qt-table compact">
          <thead>
            <tr>
              <th>券商</th><th className="num">报了多少只</th>
              {tenors.map(t => <th key={t} className="num">{t} 个月整体</th>)}
              <th className="num">低价票 / 高价票</th><th className="num">它最便宜的</th><th className="num">按档报的</th><th className="num">自相矛盾的</th>
            </tr>
          </thead>
          <tbody>
            {d.compare.map(c => {
              const l3 = c.levels.find(l => l.tenor === 3) ?? c.levels[0]
              return (
                <tr key={c.broker}>
                  <td><b>{c.broker}</b></td>
                  <td className="num">{c.codes.toLocaleString()}<small>个股 {c.stocks} · ETF {c.etfs}</small></td>
                  {tenors.map(t => {
                    const l = c.levels.find(x => x.tenor === t)
                    return <td key={t} className="num">{!l ? '—' : l.used ? dear(l.level) : <span className="muted" title={`和别家共同报价只有 ${l.n} 只，算不准`}>太少</span>}</td>
                  })}
                  <td className="num">{l3 ? <>{dear(l3.low)} / {dear(l3.high)}</> : '—'}</td>
                  <td className="num">{c.compared ? <>{c.cheapest.toLocaleString()} 只<small>共比 {c.compared.toLocaleString()} 只，占 {pct0(c.cheapest / c.compared)}</small></> : '—'}</td>
                  <td className="num">{c.tiered ? `${c.tiered} 只` : '—'}</td>
                  <td className="num">{c.odd ? `${c.odd} 只` : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="small muted">
        “整体”是这家的报价和各家中间价比，一般贵多少或便宜多少。“低价票 / 高价票”是在最便宜、最贵那两成票上分别贵多少，看得出每家定价的坡度。
        “它最便宜的”按原始报价比（去询价付的就是原价），只看两家以上都报了 3 个月平值的票。
      </p>
    </section>
  )
}

/** 按行业看：一家券商和它上一份比，哪个行业整片撤了报价、整片涨了价。 */
export function SectorMoves({ d }: { d: QuoteDay }) {
  if (d.sectors.length === 0) return null
  return (
    <section className="card">
      <h2 className="card-title">按行业看<span className="muted">每家和它自己上一份比</span></h2>
      {d.sectors.map(b => {
        const hot = b.sectors.filter(s => s.flags.length)
        const rows = (hot.length ? hot : b.sectors.slice(0, 5)).slice(0, 10)
        return (
          <div key={b.broker} className="qt-sector">
            <p className="qt-sector-head">
              <b>{b.broker}</b>
              <span>{b.prev_date.slice(5)} → 这次：{b.overall.n.toLocaleString()} 只里停报 {b.overall.dropped}（{pct0(b.overall.dropped_rate)}），
                留下的涨价 {b.overall.raised}（{pct0(b.overall.raised_rate)}）、降价 {b.overall.cut}，新报 {b.overall.new}</span>
              {b.floor && <span className="qt-tag">保底价 {(b.floor.prev * 100).toFixed(2)}% → {(b.floor.now * 100).toFixed(2)}%</span>}
            </p>
            {hot.length === 0 && <p className="small muted">没有哪个行业特别突出，下面是停报最多的几个。</p>}
            <table className="qt-table compact">
              <thead><tr><th>行业</th><th className="num">上一份几只</th><th className="num">停报</th><th className="num">留下的里涨价</th><th className="num">留下的里降价</th><th>提示</th></tr></thead>
              <tbody>
                {rows.map(s => (
                  <tr key={s.sector}>
                    <td><b>{s.sector}</b></td><td className="num">{s.n}</td>
                    <td className="num">{s.dropped} <small className="inl">{pct0(s.dropped_rate)}</small></td>
                    <td className="num">{s.raised} <small className="inl">{pct0(s.raised_rate)}</small></td>
                    <td className="num">{s.cut} <small className="inl">{pct0(s.cut_rate)}</small></td>
                    <td>{s.flags.map(f => <span key={f} className={`qt-tag qt-f-${f}`}>{f === 'dropped' ? '整片撤报价' : f === 'raised' ? '整片涨价' : '整片降价'}</span>)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )
      })}
      <p className="small muted">
        {d.params
          ? <>行业里上一份至少 {d.params.sector_min} 只，比例到 {pct0(d.params.sector_rate)}，而且至少是这家整体比例的 {d.params.sector_times} 倍，才提示。ETF 单算一类。</>
          : <>一个行业里的票被这家券商成片停报或涨价、明显高于它整体的比例时才提示。ETF 单算一类。</>}
      </p>
    </section>
  )
}

/** 一个月内有限售解禁的票：解禁多大，券商给近月加价了没有。 */
export function Unlocks({ d, admin = false }: { d: QuoteDay; admin?: boolean }) {
  if (!d.events_synced) return (
    <section className="card">
      <h2 className="card-title">一个月内有解禁的票</h2>
      <div className="state">这一天还没查过解禁。{admin && '在上面“自动取数”里点“解禁和公告 · 现在查”。'}</div>
    </section>
  )
  const base = d.stats?.near_base
  return (
    <section className="card">
      <h2 className="card-title">一个月内有解禁的票<span className="muted">{d.unlocks.length} 只 · 解禁占流通股 1% 以上、今天有报价</span></h2>
      {d.unlocks.length === 0 ? <div className="state">没有。</div> : (
        <div className="table-wrap">
          <table className="qt-table compact">
            <thead><tr><th>票</th><th>解禁日</th><th className="num">占流通股</th><th>股份类型</th><th className="num">近月 ÷ 远月</th><th className="num">报价 ÷ 实际波动</th></tr></thead>
            <tbody>
              {d.unlocks.map(u => (
                <tr key={u.code + u.event_date}>
                  <td className="qt-name"><Link to={`/picks/quotes/${u.code}?date=${d.date}`}><b>{u.name ?? displayCode(u.code)}</b></Link><small>{displayCode(u.code)}</small></td>
                  <td>{u.event_date.slice(5)}</td><td className="num">{u.value?.toFixed(1)}%</td><td className="muted">{u.text}</td>
                  <td className="num">{u.near?.toFixed(2) ?? '—'}</td><td className="num">{u.ratio?.toFixed(2) ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <p className="small muted">
        “近月 ÷ 远月”是 1 个月和 3 个月平值报价折合的波动率之比（各家里最高的那个），今天一般是 {base?.toFixed(2) ?? '—'} 倍；明显更高说明券商给近月加了价。
        解禁很大但这个数没抬高的，值得看一眼。数据来自 iFinD，查的是报价日那天已知的未来 3 个月解禁。
      </p>
    </section>
  )
}
