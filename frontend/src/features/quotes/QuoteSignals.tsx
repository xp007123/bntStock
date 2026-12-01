import { useMemo } from 'react'
import { Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import {
  markQuote, QUOTE_MARK_TAGS, type QuoteDay, type QuoteLevel, type QuoteMark, type QuoteMarkTag, unmarkQuote, useMe,
} from '../../api/client'
import { displayCode, fmtPct, trendClass } from '../../lib/format'

const ORDER: QuoteLevel[] = ['high', 'watch', 'obs']
const HINT: Record<QuoteLevel, string> = {
  high: '三家以上同时涨价，或者已经到“关注”、最近几天又反复出现',
  watch: '两家以上券商同时给这只票涨了价',
  obs: '只有一家券商给这只票明显涨了价，先看着',
}

/** 这一天每只票被谁标了什么（一张名单里反复用）。 */
export function useMarksByCode(marks: QuoteMark[]) {
  return useMemo(() => {
    const m = new Map<string, QuoteMark[]>()
    marks.forEach(x => m.set(x.code, [...(m.get(x.code) ?? []), x]))
    return m
  }, [marks])
}

/** 一只票的标记下拉：自己的标记可以改、可以取消；别人的标记只读（管理员才拿得到）。 */
export function MarkCell({ date, code, marks }: { date: string; code: string; marks: QuoteMark[] }) {
  const me = useMe()
  const qc = useQueryClient()
  const mine = marks.find(m => m.user_id === me.data?.id)
  const others = marks.filter(m => m.user_id !== me.data?.id)
  async function set(tag: QuoteMarkTag | '') {
    if (!tag) await unmarkQuote(date, code)
    else await markQuote({ date, code, tag, note: mine?.note })
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }
  return (
    <td className="qt-marks">
      <select className={`qt-mark-sel ${mine ? 'on' : ''}`} value={mine?.tag ?? ''} aria-label="标记" onChange={e => set(e.target.value as QuoteMarkTag | '')}>
        <option value="">{mine ? '取消标记' : '标记'}</option>
        {QUOTE_MARK_TAGS.map(t => <option key={t} value={t}>{t}</option>)}
      </select>
      {others.length > 0 && <small className="muted">{others.map(m => `${m.username}：${m.tag}`).join('，')}</small>}
      {mine?.note && <small className="muted">备注：{mine.note}</small>}
    </td>
  )
}

/** 期权费异动：同一家券商和它上一份比，扣掉这家当天的整体调价后，哪些票被单独涨了价。按 高置信 / 关注 / 观察 三档分开列。 */
export default function Signals({ d }: { d: QuoteDay }) {
  const marks = useMarksByCode(d.marks)
  const fresh = d.brokers.filter(b => b.prev_date && !b.unchanged && !b.systemic)
  const notes = [
    ...d.brokers.filter(b => !b.prev_date).map(b => `${b.broker} 是第一份报价，没有上一份可比`),
    ...d.brokers.filter(b => b.unchanged).map(b => `${b.broker} 这份和上一份完全一样，可能还没更新，今天不参与比较`),
    ...d.brokers.filter(b => b.systemic).map(b => `${b.broker} 今天给很多票都涨了价，算整体收紧，不逐只定级`),
  ]
  const quota = d.brokers.filter(b => b.quota && b.quota_prev).map(b => b.broker)
  const hasSince = d.signals.some(s => s.since)
  return (
    <>
      <section className="card qt-sig-intro">
        <p>
          拿每家券商今天的报价和它自己上一份比，先扣掉这家当天的整体涨跌，再看哪些票被<b>单独</b>涨了价。
          几家同时涨、或者连着几天涨，说明可能有人在大量买这只票的期权。
        </p>
        <p className="small muted">
          今天能比的：{fresh.length ? fresh.map(b => b.broker).join('、') : '没有'}。
          {notes.length > 0 && <> {notes.join('；')}。</>}
          {' '}额度能比的：{quota.length ? quota.join('、') : '今天没有（要这家连着两份都有额度表）'}。
        </p>
      </section>
      {d.signals.length === 0 && <div className="card state">今天没有票够得上。期权费没有被单独大幅上调的。</div>}
      {ORDER.map(level => {
        const list = d.signals.filter(s => s.level === level)
        if (!list.length) return null
        return (
          <section key={level} className="card qt-list">
            <h2 className="card-title"><span className={`qt-tag qt-t-${level}`}>{d.levels[level]}</span>{list.length} 只<span className="muted">{HINT[level]}</span></h2>
            <div className="table-wrap">
              <table className="qt-table">
                <thead><tr><th>票</th><th>期权费怎么变的</th>{hasSince && <th className="num">报价日到现在</th>}<th className="num">标记</th></tr></thead>
                <tbody>
                  {list.map(s => (
                    <tr key={s.code} className={s.weak ? 'qt-weak' : ''}>
                      <td className="qt-name">
                        <Link to={`/picks/quotes/${s.code}?date=${d.date}`}><b>{s.name ?? displayCode(s.code)}</b></Link>
                        <small>{displayCode(s.code)}{s.kind === 'etf' ? ' · ETF' : ''}</small>
                      </td>
                      <td className="qt-sig-why">
                        {s.brokers.map(b => (
                          <div key={b.broker} className="qt-sig-move">
                            <b>{b.broker}</b>
                            <span>{b.tenor} 个月平值 <span className="num">{(b.fee_p * 100).toFixed(2)}% → {(b.fee * 100).toFixed(2)}%</span></span>
                            <span className="qt-sig-ex">多涨 <b className="num">{(b.ex_abs * 100).toFixed(2)}</b> 个百分点（{fmtPct(b.ex_rel, 0)}）</span>
                          </div>
                        ))}
                        {s.quota.map(q => <div key={q.broker} className="qt-sig-move"><b>{q.broker}</b><span>额度从 {q.cap_p} 万变成 {q.cap} 万</span></div>)}
                        {s.days > 1 && <div className="small qt-sig-days">最近 {d.params?.sig_days ?? 5} 个报价日里第 {s.days} 次出现</div>}
                        {s.flags.length > 0 && (
                          <ul className="qt-sig-flags small">
                            <li className="muted">{s.raw_level !== s.level ? `本来是“${d.levels[s.raw_level]}”，降了一档：` : '要打折扣看：'}</li>
                            {s.flags.map((f, i) => <li key={i}>{f.text}</li>)}
                          </ul>
                        )}
                      </td>
                      {hasSince && <td className={`num ${trendClass(s.since?.ret)}`}>{s.since ? <>{fmtPct(s.since.ret, 1)}<small>{s.since.days} 个交易日</small></> : <span className="muted">—</span>}</td>}
                      <MarkCell date={d.date!} code={s.code} marks={marks.get(s.code) ?? []} />
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        )
      })}
      <p className="small muted qt-sig-foot">这是对券商报价变化的统计观察，不构成买卖建议。门槛是临时定的，怎么分档见“统计与口径”。</p>
    </>
  )
}
