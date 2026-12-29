import { useState } from 'react'
import { Link } from 'react-router-dom'
import { type Mood, type MoodLine, type MoodState, useMood } from '../../api/client'
import DatePicker from '../../components/DatePicker'
import { fmtPct, trendClass } from '../../lib/format'
import './mood.css'

const pct = (v: number | null | undefined, d = 0) => (v == null ? '—' : `${(v * 100).toFixed(d)}%`)
export const MOOD_NAMES: Record<MoodState, string> = { hot: '亢奋', split: '分歧', ebb: '退潮', ice: '冰点', quiet: '冷清', normal: '平常' }
const BREADTH = (v: number) => (v >= 0.8 ? '普涨' : v >= 0.6 ? '多数在涨' : v > 0.4 ? '涨跌各半' : v > 0.2 ? '多数在跌' : '普跌')

/** 一根表：在过去一年里排在什么位置（0–100）。赚钱用红，亏钱用绿，和涨跌同一套颜色。群聊里的情绪卡也用它。 */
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
 * 情绪地图：横轴赚钱效应、纵轴亏钱效应（都是 0–100）。四个角就是四种状态，中间是平常。
 * 大点是这一天，拖在后面的小点是之前几天——一眼看出情绪往哪边走。
 */
function MoodMap({ trail }: { trail: { date: string; earn: number | null; lose: number | null }[] }) {
  const S = 176, P = 10, W = S - P * 2
  const pts = trail.filter(t => t.earn != null && t.lose != null).map(t => ({ x: P + (t.earn! / 100) * W, y: P + (1 - t.lose! / 100) * W, date: t.date }))
  const now = pts[pts.length - 1]
  const at = (v: number) => P + (v / 100) * W
  return (
    <svg className="mx-map" viewBox={`0 0 ${S} ${S}`} role="img" aria-label="情绪地图：越靠右赚钱效应越强，越靠上亏钱效应越强">
      <rect x={P} y={P} width={W} height={W} rx="10" className="frame" />
      <line x1={at(40)} y1={P} x2={at(40)} y2={S - P} /><line x1={at(60)} y1={P} x2={at(60)} y2={S - P} />
      <line x1={P} y1={at(40)} x2={S - P} y2={at(40)} /><line x1={P} y1={at(60)} x2={S - P} y2={at(60)} />
      <text x={P + 8} y={P + 16}>退潮</text><text x={S - P - 8} y={P + 16} textAnchor="end">分歧</text>
      <text x={P + 8} y={S - P - 8}>冷清</text><text x={S - P - 8} y={S - P - 8} textAnchor="end">亢奋</text>
      {pts.length > 1 && <polyline points={pts.map(p => `${p.x},${p.y}`).join(' ')} className="trail" />}
      {pts.slice(0, -1).map((p, i) => <circle key={p.date} cx={p.x} cy={p.y} r="3" className="past" style={{ opacity: 0.25 + 0.5 * ((i + 1) / pts.length) }}><title>{p.date.slice(5)}</title></circle>)}
      {now && <><circle cx={now.x} cy={now.y} r="9" className="halo" /><circle cx={now.x} cy={now.y} r="5" className="now" /></>}
    </svg>
  )
}

/** 每一样是在问什么、那个数是什么意思。结论和数都来自接口，这里只是固定的说明。 */
const ENV: Record<string, [string, string]> = {
  volume: ['成交多不多', '全市场成交额，和前 20 天的平均比'],
  margin: ['借钱炒股的人', '融资余额的变化，截至上一个交易日'],
  basis: ['怕不怕跌', '股指期货和现货的差价，越低说明越怕跌'],
  vix: ['美国那边怕不怕', '美股恐慌指数，和 A 股关系不大，只当参考'],
  liquidity: ['银行间的钱松不松', '银行之间借 7 天钱的利率，越低钱越松'],
  equity: ['股票比国债划算吗', '股票分红率减去国债利率，越高股票越划算'],
  credit: ['担不担心企业还不上钱', '企业借钱比国家多付的利息，越少越放心'],
  term: ['看不看好经济', '10 年国债利率比 1 年的高多少，越高越看好'],
}
const HEAT = ['冷', '平常', '热']

/** 一格：问什么 → 结论 → 三格冷热条 → 数和它的意思。冷热条所有格子同一个方向：左绿冷、右红热。 */
function EnvTile({ line }: { line: MoodLine }) {
  const [ask, mean] = ENV[line.key] ?? [line.label, '']
  const g = line.grade == null ? null : Math.sign(line.grade)
  return (
    <li title={line.detail}>
      <small>{ask}</small>
      <b>{line.short ?? line.say}</b>
      {g != null && <div className={`heat3 ${g < 0 ? 'cold' : g > 0 ? 'warm' : ''}`} role="img" aria-label={HEAT[g + 1]}>{HEAT.map((h, i) => <i key={h} className={i === g + 1 ? 'on' : ''} />)}</div>}
      {line.value ? <p><span className="num">{line.value}</span>{mean}</p> : <p>{line.detail}</p>}
    </li>
  )
}

/**
 * 今天的情绪：收盘后的复盘。先结论（墨黑主卡：状态、一句话、情绪地图、六个数），再证据（节奏、梯队、题材、环境）。
 * 数字全部来自引擎；那句话是规则拼的，不是模型写的。只描述，不当信号。口径说明收在最下面。
 */
export default function MoodCard() {
  const [date, setDate] = useState<string | undefined>(undefined)     // 不选就是最新一天
  const q = useMood(date)
  const d: Mood | undefined = q.data
  if (q.isLoading) return <section className="card"><div className="card-title"><span>今天的情绪</span></div><p className="muted">正在复盘（第一次要算几秒）…</p></section>
  if (q.isError || !d) return null
  const f = d.facts
  const th = d.themes
  const days = d.available?.length ? d.available : d.strip.map(s => s.date)
  const pick = (v: string) => setDate(v === d.latest ? undefined : v)
  const when = d.is_latest ? '今天' : '当天'
  const style = d.angles.find(a => a.key === 'style')
  const levels = Object.entries(d.ladder.levels).map(([k, v]) => [Number(k), v] as const).sort((a, b) => b[0] - a[0])
  const here = d.strip.findIndex(s => s.date === d.date)
  const trail = here >= 0 ? d.strip.slice(Math.max(0, here - 3), here + 1) : [{ date: d.date, earn: d.earn, lose: d.lose }]
  const [head, ...rest] = d.summary.replace(/。$/, '').split('；')
  const peak = Math.max(1, ...d.strip.map(s => Math.max(s.zt, s.dt)))
  const h = (n: number) => `${Math.max(n > 0 ? 6 : 0, Math.sqrt(n / peak) * 100)}%`
  const topZt = Math.max(1, ...(th?.concepts ?? []).map(c => c.zt))
  const stats: [string, string, string?][] = [
    ['涨停', String(f.zt), 'up'], ['跌停', String(f.dt), 'down'], ['炸板率', pct(f.bomb)],
    [`昨天涨停的${when}`, fmtPct(f.relay, 1), trendClass(f.relay)], ['晋级率', pct(f.promo)], ['大面率', pct(f.burn)],
  ]

  return (
    <div className="mx fade-in">
      <header className="mx-bar">
        <div><h1>{d.is_latest ? '今天的情绪' : `${d.date.slice(5)} 的情绪`}</h1><span className="muted">收盘后的复盘 · 只是描述，不是信号</span></div>
        <div className="mx-nav">
          {!d.is_latest && <button type="button" className="btn" onClick={() => setDate(undefined)}>回到最新</button>}
          <DatePicker size="sm" value={date && days.includes(date) ? date : d.date} days={days} busy={q.isPlaceholderData} onChange={pick} />
        </div>
      </header>

      {/* 结论：这一屏唯一的墨黑主卡 */}
      <section className="mx-hero">
        <div className="say">
          <span className="label">{d.date.slice(5)} 收盘{d.frozen ? ' · 当天存下的原样' : ''}</span>
          <h2>{d.state ? MOOD_NAMES[d.state] : '—'}</h2>
          <p>{head.replace(/^(今天|当天)[^：]*：/, '')}</p>
          {rest.length > 0 && <ul>{rest.map(r => <li key={r}>{r}</li>)}</ul>}
        </div>
        <div className="map">
          <MoodMap trail={trail} />
          <div className="two">
            <div className="earn"><small>赚钱效应</small><b className="num">{d.earn == null ? '—' : Math.round(d.earn)}</b><i><u style={{ width: `${d.earn ?? 0}%` }} /></i></div>
            <div className="lose"><small>亏钱效应</small><b className="num">{d.lose == null ? '—' : Math.round(d.lose)}</b><i><u style={{ width: `${d.lose ?? 0}%` }} /></i></div>
            <span>0–100：和过去一年的每一天比</span>
          </div>
        </div>
        <dl className="stats">
          {stats.map(([k, v, c]) => <div key={k}><dt>{k}</dt><dd className={`num ${c ?? ''}`}>{v}</dd></div>)}
        </dl>
      </section>

      {/* 节奏：近 30 个交易日，红柱涨停、绿柱跌停，点一根回看那天 */}
      <section className="card mx-rhythm">
        <div className="card-title"><span>近 {d.strip.length} 个交易日</span><span className="muted">红柱涨停家数、绿柱跌停家数 · 点一根回看那天</span></div>
        <div className="cols">
          {d.strip.map(s => (
            <button type="button" key={s.date} className={s.date === d.date ? 'on' : ''} onClick={() => pick(s.date)} aria-pressed={s.date === d.date}
              aria-label={`回看 ${s.date.slice(5)}`} title={`${s.date.slice(5)} ${s.state ? MOOD_NAMES[s.state] : '—'} · 涨停 ${s.zt} 跌停 ${s.dt}`}>
              <span className="up"><i style={{ height: h(s.zt) }} /></span>
              <em className={s.state ?? 'none'} />
              <span className="down"><i style={{ height: h(s.dt) }} /></span>
            </button>
          ))}
        </div>
        <div className="legend">
          {(Object.keys(MOOD_NAMES) as MoodState[]).map(k => <span key={k}><em className={k} />{MOOD_NAMES[k]}</span>)}
          <span className="tick">{d.strip[0]?.date.slice(5)} → {d.strip[d.strip.length - 1]?.date.slice(5)}</span>
        </div>
      </section>

      <div className="mx-two">
        {/* 连板梯队 */}
        <section className="card mx-ladder">
          <div className="card-title"><span>连板梯队</span><span className="muted">最高 {d.ladder.height} 板 · 首板 {d.ladder.first} 只</span></div>
          {levels.length === 0 ? <p className="muted">{when}没有两连板以上的票。</p> : (
            <ol>
              {levels.map(([n, count], i) => {
                const names = d.ladder.stocks.filter(s => s.streak === n)
                return (
                  <li key={n} className={i === 0 ? 'top' : ''}>
                    <b className="num">{n}<small>板</small></b>
                    <div>{names.map(s => <Link key={s.code} to={`/ask/stock?code=${s.code}`}>{s.name}</Link>)}{count > names.length && <span>等 {count} 只</span>}</div>
                  </li>
                )
              })}
            </ol>
          )}
        </section>

        {/* 题材和行业 */}
        {th && (
          <section className="card mx-themes">
            <div className="card-title"><span>涨停扎堆在哪</span>{th.concepts.length > 0 && th.covered != null && <span className="muted">这几个题材占了{when}涨停的 {pct(th.covered)}</span>}</div>
            {th.concepts.length === 0 ? <p className="muted">{when}涨停很分散，没有明显扎堆的题材。</p> : (
              <ul className="themes">
                {th.concepts.map(c => (
                  <li key={c.name} title={c.also.length ? `同一批票还有：${c.also.join('、')}` : undefined}>
                    <div><b>{c.name}</b>{c.days >= 2 && <span className="tag plain">连 {c.days} 天</span>}{c.also.length > 0 && <small>{c.also.slice(0, 2).join(' · ')}</small>}</div>
                    <i><u style={{ width: `${(c.zt / topZt) * 100}%` }} /></i>
                    <em className="num">{c.zt}<small> 只</small></em>
                    {c.pct20 != null && <span className="ran num">指数近 20 天 <b className={trendClass(c.pct20)}>{fmtPct(c.pct20, 1)}</b></span>}
                  </li>
                ))}
              </ul>
            )}
            {th.breadth != null && (
              <div className="breadth" title={`${th.groups} 个${th.level}行业里 ${pct(th.breadth)} 在涨`}>
                <span>行业</span>
                <i><u style={{ width: `${th.breadth * 100}%` }} /></i>
                <b>{BREADTH(th.breadth)}</b><small className="num">{pct(th.breadth)} 在涨</small>
              </div>
            )}
            <div className="movers">
              <div><small>涨得最多</small>{th.best.map(i => <span key={i.name}>{i.name}<em className={`num ${trendClass(i.median)}`}>{fmtPct(i.median, 1)}</em></span>)}</div>
              <div><small>跌得最多</small>{th.worst.map(i => <span key={i.name}>{i.name}<em className={`num ${trendClass(i.median)}`}>{fmtPct(i.median, 1)}</em></span>)}</div>
            </div>
          </section>
        )}
      </div>

      {/* 人气：大家都在盯着谁，以及历史上最热的票后来怎么样 */}
      {d.heat && d.heat.stocks.length > 0 && (
        <section className="card mx-heat">
          <div className="card-title"><span>大家都在盯着谁</span><span className="muted">{d.heat.late ? '前一个交易日' : when}人气最高的 {d.heat.stocks.length} 只 · 不是推荐</span></div>
          <ol>
            {d.heat.stocks.map(s => (
              <li key={s.code}>
                <i className="num">{s.rank}</i>
                <span><Link to={`/ask/stock?code=${s.code}`}>{s.name}</Link>{s.prev != null && s.prev > s.rank + 20 && <small>从第 {s.prev} 冲上来</small>}</span>
                {s.pct != null && <em className={`num ${trendClass(s.pct)}`}>{fmtPct(s.pct, 1)}</em>}
              </li>
            ))}
          </ol>
          <p>{d.heat.lesson}。</p>
        </section>
      )}

      {/* 环境：两句结论，每句下面几格证据。上面是今天的，下面是一年半载才变的 */}
      {(d.angles.length > 0 || (d.money ?? []).length > 0) && (
        <section className="card mx-env">
          <div className="card-title"><span>钱和恐慌</span><span className="key"><i className="cold" />冷、紧<i className="mid" />平常<i className="warm" />热、松</span></div>
          {d.angles.length > 0 && (
            <div className="group">
              <header><em>{when}</em><h3>{d.gist?.now ?? `${when}的钱和恐慌`}</h3>{style && <span title={style.detail}>{style.say}</span>}</header>
              <ul>{d.angles.filter(a => a.key !== 'style').map(a => <EnvTile key={a.key} line={a} />)}</ul>
            </div>
          )}
          {(d.money ?? []).length > 0 && (
            <div className="group">
              <header><em>大环境</em><h3>{d.gist?.slow ?? d.money_word ?? '钱多不多'}</h3><span>一年半载才变，管不了明天</span></header>
              <ul>{d.money!.map(a => <EnvTile key={a.key} line={a} />)}</ul>
            </div>
          )}
        </section>
      )}

      {/* 实话和口径：收起来，想看再展开 */}
      <footer className="mx-foot">
        {d.state && d.after.n >= 20 && d.after.burn != null && d.after.base_burn != null && (
          <p>说句实话：过去三年“{MOOD_NAMES[d.state]}”出现过 {d.after.n} 天，第二天吃大面的平均占 <b className="num">{pct(d.after.burn)}</b>，平时 <b className="num">{pct(d.after.base_burn)}</b>
            {Math.abs(d.after.burn - d.after.base_burn) < 0.02 ? '，差别不大。这页只帮你看清今天，别拿它猜第二天。' : '。亏钱那一面有点惯性，赚钱那一面基本没有。'}</p>
        )}
        <details>
          <summary>这些数怎么算的</summary>
          <ul>
            <li>赚钱效应、亏钱效应是 0–100：和过去一年的每一天比，{when}排在什么位置。涨停、跌停不含 ST、北交所和上市不满一个半月的新股。</li>
            <li>炸板 = 当天最高价到过涨停价、收盘没封住。大面 = 昨天涨停、今天跌超 5%。</li>
            {th && <li>题材按同花顺概念，行业按{th.level}；行业涨跌取行业里居中的那只票。{!d.is_latest && !d.frozen && '这一天没有存下当时的复盘，是用最新的板块归属重算的，题材和当时看到的可能略有出入。'}{d.frozen && '这是当天收盘后存下来的原样。'}</li>}
            <li>绿、灰、红三档，按每一样自己的历史或近期变化定，鼠标停在格子上看完整数字。美国 VIX 和 A 股短线情绪的关系历来不强，只当参考；期货贴水在分红季天然偏低。</li>
          </ul>
        </details>
      </footer>
    </div>
  )
}
