import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { type Mood, type MoodState, useMood } from '../../api/client'
import { fmtPct, trendClass } from '../../lib/format'
import './mood.css'

const pct = (v: number | null | undefined, d = 0) => (v == null ? '—' : `${(v * 100).toFixed(d)}%`)
export const MOOD_NAMES: Record<MoodState, string> = { hot: '亢奋', split: '分歧', ebb: '退潮', ice: '冰点', quiet: '冷清', normal: '平常' }
const BREADTH = (v: number) => (v >= 0.8 ? '普涨' : v >= 0.6 ? '多数行业在涨' : v > 0.4 ? '涨跌各半' : v > 0.2 ? '多数行业在跌' : '普跌')

/** 一根表：在过去一年里排在什么位置（0–100）。赚钱用红，亏钱用绿，和涨跌同一套颜色。 */
export function Gauge({ label, value, kind }: { label: string; value: number | null; kind: 'earn' | 'lose' }) {
  return (
    <div className={`mood-gauge ${kind}`}>
      <span>{label}</span>
      <div className="mood-track" role="img" aria-label={`${label} ${value == null ? '暂无' : Math.round(value)}`}><i style={{ width: `${Math.max(0, Math.min(100, value ?? 0))}%` }} /></div>
      <b className="num">{value == null ? '—' : Math.round(value)}</b>
    </div>
  )
}

/**
 * 今天的情绪：收盘后的复盘，四个角度——短线情绪、板块、钱和恐慌、风格。
 * 数字全部来自引擎；最上面那句话是规则拼的，不是模型写的。只描述，不当信号。
 */
export default function MoodCard() {
  const [date, setDate] = useState<string | undefined>(undefined)     // 不选就是最新一天
  const q = useMood(date)
  const d: Mood | undefined = q.data
  if (q.isLoading) return <section className="card mood"><div className="card-title"><span>今天的情绪</span></div><p className="muted">正在复盘（第一次要算几秒）…</p></section>
  if (q.isError || !d) return null
  const f = d.facts
  const th = d.themes
  const days = d.available?.length ? d.available : d.strip.map(s => s.date)
  const at = days.indexOf(d.date)
  const pick = (v: string) => setDate(v === d.latest ? undefined : v)
  const go = (i: number) => { const v = days[i]; if (v) pick(v) }
  const stripGo = (i: number) => { const s = d.strip[i]; if (s) pick(s.date) }
  const when = d.is_latest ? '今天' : '当天'
  const levels = Object.entries(d.ladder.levels).map(([k, v]) => [Number(k), v] as const).sort((a, b) => b[0] - a[0])
  return (
    <section className="card mood fade-in">
      <div className="card-title">
        <span>{d.is_latest ? '今天的情绪' : `${d.date.slice(5)} 的情绪`}{d.state && <em className={`mood-state ${d.state}`}>{MOOD_NAMES[d.state]}</em>}</span>
        <span className="mood-nav">
          <button type="button" onClick={() => go(at - 1)} disabled={at <= 0} aria-label="前一个交易日"><ChevronLeft size={16} /></button>
          <select className="num" value={d.date} onChange={e => pick(e.target.value)} aria-label="选一天回看">
            {[...days].reverse().map(v => <option key={v} value={v}>{v}</option>)}
          </select>
          <button type="button" onClick={() => go(at + 1)} disabled={at < 0 || at >= days.length - 1} aria-label="后一个交易日"><ChevronRight size={16} /></button>
          {!d.is_latest && <button type="button" className="back" onClick={() => setDate(undefined)}>回到最新</button>}
          <span className="muted">收盘后的复盘 · 只是描述，不是信号</span>
        </span>
      </div>
      <p className="mood-say">{d.summary}</p>

      <div className="mood-grid">
        <div className="mood-block">
          <h3>短线情绪</h3>
          <Gauge label="赚钱效应" value={d.earn} kind="earn" />
          <Gauge label="亏钱效应" value={d.lose} kind="lose" />
          <p className="mood-foot">两个数是 0–100：和过去一年的每一天比，今天排在什么位置。涨停、跌停不含 ST、北交所和上市不满一个半月的新股。</p>
          <div className="mood-facts">
            <span>涨停 <b className="num up">{f.zt}</b></span>
            <span>跌停 <b className="num down">{f.dt}</b></span>
            <span>炸板率 <b className="num">{pct(f.bomb)}</b></span>
            <span>前一天涨停的{when} <b className={`num ${trendClass(f.relay)}`}>{fmtPct(f.relay, 1)}</b></span>
            <span>晋级率 <b className="num">{pct(f.promo)}</b></span>
            <span>大面率 <b className="num">{pct(f.burn)}</b></span>
          </div>
        </div>

        <div className="mood-block">
          <h3>连板梯队<span className="muted">最高 {d.ladder.height} 板 · 首板 {d.ladder.first} 只</span></h3>
          {levels.length === 0 ? <p className="muted">{when}没有两连板以上的票。</p> : (
            <ul className="mood-ladder">
              {levels.map(([n, count]) => (
                <li key={n}>
                  <b className="num">{n} 板</b>
                  <span>{d.ladder.stocks.filter(s => s.streak === n).map(s => <Link key={s.code} to={`/ask/stock?code=${s.code}`}>{s.name}</Link>)}
                    {count > d.ladder.stocks.filter(s => s.streak === n).length && <i>等 {count} 只</i>}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>

      {th && (
        <div className="mood-block">
          <h3>板块{th.breadth != null && <span className="muted">{th.groups} 个{th.level}行业里 {pct(th.breadth)} 在涨 · {BREADTH(th.breadth)}</span>}</h3>
          {th.concepts.length > 0 && (
            <div className="mood-themes">
              {th.concepts.map(c => (
                <div key={c.name}>
                  <b>{c.name}</b>
                  <span><em className="num up">{c.zt}</em> 只涨停 / {c.n} 只{c.days >= 2 && <> · 连着 {c.days} 天</>}</span>
                  {c.also.length > 0 && <small>同一批票还有：{c.also.join('、')}</small>}
                </div>
              ))}
            </div>
          )}
          <p className="mood-line">涨停最多的行业：{th.industries.length ? th.industries.map(i => `${i.name} ${i.zt} 只`).join('、') : `${when}没有`}</p>
          <p className="mood-line">涨得最多：{th.best.map(i => <span key={i.name}>{i.name} <em className={`num ${trendClass(i.median)}`}>{fmtPct(i.median, 1)}</em></span>)}
            <i className="sep" />跌得最多：{th.worst.map(i => <span key={i.name}>{i.name} <em className={`num ${trendClass(i.median)}`}>{fmtPct(i.median, 1)}</em></span>)}</p>
          <p className="mood-foot">题材按同花顺概念，行业按{th.level}；行业涨跌取行业里居中的那只票。{th.concepts.length > 0 && th.covered != null && <>上面几个题材盖住了{when} {pct(th.covered)} 的涨停股。</>}{!d.is_latest && !d.frozen && <>这一天没有存下当时的复盘，是用最新的板块归属重算的，题材和当时看到的可能略有出入。</>}{d.frozen && <>这是当天收盘后存下来的原样。</>}</p>
        </div>
      )}

      {d.angles.length > 0 && (
        <div className="mood-block">
          <h3>钱、恐慌和风格</h3>
          <ul className="mood-angles">
            {d.angles.map(a => <li key={a.key}><span>{a.label}</span><b>{a.say}</b><small>{a.detail}</small></li>)}
          </ul>
        </div>
      )}

      {(d.money ?? []).length > 0 && (
        <div className="mood-block">
          <h3>钱多不多{d.money_word && <em className="mood-money">{d.money_word}</em>}<span className="muted">这几样一年半载才变，和上面的短线情绪不是一回事</span></h3>
          <ul className="mood-angles">
            {d.money!.map(a => <li key={a.key}><span>{a.label}</span><b>{a.say}</b><small>{a.detail}</small></li>)}
          </ul>
        </div>
      )}

      <div className="mood-block">
        <h3>近 {d.strip.length} 个交易日<span className="muted">点哪一天就回看哪一天 · 情绪变得很快，一种状态通常只持续一两天</span></h3>
        <div className="mood-strip">
          {d.strip.map((s, i) => (
            <button type="button" key={s.date} className={`${s.state ?? 'none'} ${s.date === d.date ? 'on' : ''}`} onClick={() => stripGo(i)} aria-pressed={s.date === d.date}
              aria-label={`回看 ${s.date.slice(5)}`} title={`${s.date.slice(5)} ${s.state ? MOOD_NAMES[s.state] : '—'} · 涨停 ${s.zt} 跌停 ${s.dt}`} />
          ))}
        </div>
        <div className="mood-legend">{(Object.keys(MOOD_NAMES) as MoodState[]).map(k => <span key={k}><i className={k} />{MOOD_NAMES[k]}</span>)}</div>
      </div>

      {d.state && d.after.n >= 20 && d.after.burn != null && d.after.base_burn != null && (
        <p className="mood-after">说句实话：过去三年“{MOOD_NAMES[d.state]}”出现过 {d.after.n} 天，第二天昨日涨停的票里吃大面的平均占 <b className="num">{pct(d.after.burn)}</b>，平时是 <b className="num">{pct(d.after.base_burn)}</b>
          {Math.abs(d.after.burn - d.after.base_burn) < 0.02 ? '，差别不大——这块只帮你看清今天，别拿它猜第二天。' : '。亏钱那一面有点惯性，赚钱那一面基本没有。'}</p>
      )}
    </section>
  )
}
