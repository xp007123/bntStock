import { useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowLeft, ArrowUpRight } from 'lucide-react'
import { markQuote, QUOTE_MARK_TAGS, type QuoteMarkTag, type QuoteStock, unmarkQuote, useMe, useQuoteNotices, useQuoteStock } from '../../api/client'
import { displayCode } from '../../lib/format'
import { FeeHistory } from './QuoteCharts'
import './quotes.css'

const p2 = (v: number | null | undefined) => (v == null ? '—' : `${(v * 100).toFixed(2)}%`)
const p0 = (v: number | null | undefined) => (v == null ? '—' : `${(v * 100).toFixed(0)}%`)
/** 期限（月）→ 问期权的交易日数 */
export const tenorDays = (m: number) => Math.min(250, m * 21)

/** 一只票的报价展开：各家怎么报、贵不贵、以前怎么报的、最近有什么公告；能标记，能带着价格去问期权。 */
export default function QuoteStockPage() {
  const { code = '' } = useParams()
  const [params] = useSearchParams()
  const date = params.get('date') ?? undefined
  const q = useQuoteStock(code, date)
  const s = q.data
  return (
    <div className="qt-stock">
      <Link to={`/picks/quotes${date ? `?date=${date}` : ''}`} className="back"><ArrowLeft size={14} />香草报价分析</Link>
      {q.isLoading ? <div className="state">读取中…</div>
        : q.isError ? <div className="state error">{q.error.message}</div>
        : !s?.date || s.quotes.length === 0 ? <div className="state">这只票在 {date ?? '最近一份'} 报价里没有。</div>
        : <StockView s={s} />}
    </div>
  )
}

function StockView({ s }: { s: QuoteStock }) {
  const brokers = [...new Set(s.quotes.map(q => q.broker))]
  const tenors = [...new Set(s.quotes.map(q => q.tenor))].sort((a, b) => a - b)
  const atmBest = new Map<number, number>()
  s.quotes.filter(q => q.strike === 100 && !q.floor).forEach(q => atmBest.set(q.tenor, Math.min(atmBest.get(q.tenor) ?? 1, q.fee)))
  // 各期限谁最便宜、比第二便宜的低多少（按原始报价）
  const cheapest = s.vols.filter(v => v.best_fee != null && v.next_fee != null && v.next_fee > v.best_fee!)
    .map(v => `${v.tenor} 个月 ${v.best_broker}（比 ${v.next_broker} 低 ${(((v.next_fee! - v.best_fee!) / v.next_fee!) * 100).toFixed(0)}%）`).join('，')
  return (
    <>
      <header className="qt-stock-head fade-in">
        <h1>{s.name ?? displayCode(s.code)}</h1>
        <span className="muted">{displayCode(s.code)}{s.kind === 'etf' ? ' · ETF' : ''} · {s.date} 的报价</span>
        {s.signals.map(x => <span key={x.level} className={`qt-tag qt-t-${x.level}`} title={x.text}>期权费异动 · {x.label}</span>)}
        {s.anomalies.map(a => <span key={a.type + (a.broker ?? '')} className={`qt-tag qt-t-${a.type}`} title={a.text}>{a.label}</span>)}
      </header>

      {s.signals.map(x => (
        <section key={x.level} className="card">
          <h2 className="card-title">期权费异动<span className={`qt-tag qt-t-${x.level}`}>{x.label}</span></h2>
          <p className="small" style={{ margin: 0 }}>{x.text}。</p>
          {x.flags.length > 0 && (
            <ul className="qt-sig-flags small">
              <li className="muted">{x.raw_level !== x.level ? '降了一档：' : '要打折扣看：'}</li>
              {x.flags.map((f, i) => <li key={i}>{f.text}</li>)}
            </ul>
          )}
        </section>
      ))}

      {s.anomalies.length > 0 && (
        <section className="card">
          <h2 className="card-title">其他值得留意的</h2>
          <ul className="qt-rules small" style={{ margin: 0, paddingLeft: 18 }}>{s.anomalies.map(a => <li key={a.type + (a.broker ?? '')}><b>{a.label}</b>：{a.text}</li>)}</ul>
        </section>
      )}

      <section className="card qt-askpanel">
        <h2 className="card-title">带着报价去问期权<span className="muted">各期限里最便宜的平值报价（保底价除外）</span></h2>
        <div className="qt-ask">
          {s.vols.filter(v => v.best_fee != null).map(v => (
            <Link key={v.tenor} className="btn" to={`/ask/option?code=${s.code}&h=${tenorDays(v.tenor)}&fee=${(v.best_fee! * 100).toFixed(2)}`}>
              {v.tenor} 个月 · {p2(v.best_fee)}（{v.best_broker}）<ArrowUpRight size={14} />
            </Link>
          ))}
        </div>
        {cheapest && <p className="qt-cheapest">问哪家：{cheapest}</p>}
      </section>

      <div className="qt-grid2">
        <section className="card">
          <h2 className="card-title">报价贵不贵<span className="muted">平值，各家最低价</span></h2>
          <table className="qt-table compact">
            <thead><tr><th>期限</th><th className="num">最低报价</th><th className="num">折合波动率</th><th className="num">实际波动</th><th className="num">倍数</th></tr></thead>
            <tbody>{s.vols.map(v => (
              <tr key={v.tenor}><td>{v.tenor} 个月</td><td className="num">{p2(v.best_fee)}<small>{v.best_broker ?? ''}</small></td>
                <td className="num">{p0(v.iv)}</td><td className="num">{p0(v.rv)}</td><td className="num">{v.ratio == null ? '—' : v.ratio.toFixed(2)}</td></tr>
            ))}</tbody>
          </table>
          <p className="small muted">倍数 = 报价折合的波动率 ÷ 这只票近期实际波动。券商报价一般都比实际波动高两成左右，贵不贵要和这家平时的水平比。</p>
        </section>
        <section className="card">
          <h2 className="card-title">平值报价的历史<span className="muted">实线 1 个月，虚线 3 个月</span></h2>
          {new Set(s.history.map(h => h.date)).size > 1
            ? <FeeHistory history={s.history} tenors={[1, 3]} />
            : <div className="state">只有一份报价，攒几天就有走势了</div>}
        </section>
      </div>

      <section className="card">
        <h2 className="card-title">各家的全部报价</h2>
        <div className="qt-grid2">
          {brokers.map(b => {
            const rows = s.quotes.filter(q => q.broker === b)
            const strikes = [...new Set(rows.map(q => q.strike))].sort((a, z) => a - z)
            return (
              <div key={b} className="table-wrap">
                <h3>{b}{rows[0]?.quota != null && <span className="qt-quota">{rows[0].quota > 0 ? `额度 ${rows[0].quota.toLocaleString()} 万` : '没有额度'}</span>}</h3>
                <table className="qt-table compact qt-matrix">
                  <thead><tr><th>行权价</th>{tenors.map(t => <th key={t} className="num">{t} 个月</th>)}</tr></thead>
                  <tbody>{strikes.map(k => (
                    <tr key={k}><td>{k}%{k === 100 ? ' 平值' : k > 100 ? ' 虚值' : ' 实值'}</td>
                      {tenors.map(t => {
                        const x = rows.find(q => q.strike === k && q.tenor === t)
                        const best = x && k === 100 && !x.floor && atmBest.get(t) === x.fee && brokers.length > 1
                        return <td key={t} className={`num ${x?.floor ? 'floor' : ''} ${best ? 'best' : ''}`} title={x?.floor ? '保底价' : undefined}>{x ? p2(x.fee) : '—'}{x?.floor ? '*' : ''}</td>
                      })}</tr>
                  ))}</tbody>
                </table>
              </div>
            )
          })}
        </div>
        <p className="small muted">带 * 的是保底价（这家券商一大批票都报这个最低价）。{brokers.length > 1 ? '加粗的是几家里最便宜的平值报价。' : ''}</p>
      </section>

      {s.unlocks && s.unlocks.length > 0 && (
        <section className="card">
          <h2 className="card-title">未来 3 个月的限售解禁<span className="muted">报价日那天查到的</span></h2>
          <ul className="qt-notices">{s.unlocks.map(u => <li key={u.event_date}><span>{u.event_date}</span><span>解禁占流通股 <b>{u.value?.toFixed(1)}%</b>，{u.text}</span></li>)}</ul>
        </section>
      )}

      <div className="qt-grid2">
        <Marks s={s} />
        <Notices s={s} />
      </div>
    </>
  )
}

function Marks({ s }: { s: QuoteStock }) {
  const me = useMe()
  const qc = useQueryClient()
  const mine = s.marks.find(m => m.user_id === me.data?.id && m.date === s.date)
  const [note, setNote] = useState(mine?.note ?? '')
  const [tag, setTag] = useState<QuoteMarkTag | null>(mine?.tag ?? null)
  async function save(t: QuoteMarkTag | null) {
    if (t == null) await unmarkQuote(s.date!, s.code)
    else await markQuote({ date: s.date!, code: s.code, tag: t, note: note.trim() || null })
    setTag(t)
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }
  return (
    <section className="card">
      <h2 className="card-title">标记<span className="muted">{s.date} 这份报价</span></h2>
      <div className="qt-mark-btns">
        {QUOTE_MARK_TAGS.map(t => <button key={t} className="qt-mark" aria-pressed={tag === t} onClick={() => save(tag === t ? null : t)}>{t}</button>)}
      </div>
      <div className="qt-note">
        <input type="text" value={note} maxLength={500} onChange={e => setNote(e.target.value)} placeholder="备注（可选），写完点保存" aria-label="备注" />
        <button className="btn" disabled={!tag} onClick={() => save(tag)}>保存</button>
      </div>
      {s.marks.length > 0 && (
        <ul className="qt-notices" style={{ marginTop: 12 }}>
          {s.marks.map(m => <li key={`${m.date}-${m.user_id}`}><span>{m.date.slice(5)}</span><span>{m.username}：<b>{m.tag}</b>{m.note ? `，${m.note}` : ''}</span></li>)}
        </ul>
      )}
    </section>
  )
}

function Notices({ s }: { s: QuoteStock }) {
  const stock = s.kind !== 'etf'
  const n = useQuoteNotices(s.code, s.date, stock)
  return (
    <section className="card">
      <h2 className="card-title">最近的公告<span className="muted">报价日前一个月到现在</span></h2>
      {!stock ? <div className="state">ETF 没有公司公告。</div>
        : n.isLoading ? <div className="state">读取中…</div>
        : n.isError ? <div className="state error">{n.error.message}</div>
        : n.data?.message && !n.data.items.length ? <div className="state">{n.data.message}</div>
        : !n.data?.items.length ? <div className="state">这段时间没有公告。</div>
        : <ul className="qt-notices">{n.data.items.slice(0, 20).map((x, i) => (
            <li key={i}><span>{x.date.slice(5)}</span><a href={x.url} target="_blank" rel="noreferrer">{x.title}</a></li>
          ))}</ul>}
    </section>
  )
}
