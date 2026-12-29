import { Link } from 'react-router-dom'
import { useWatchExposure } from '../../api/client'
import ExposureBar from '../../components/ExposureBar'
import './exposure.css'

const pct = (v: number) => `${Math.round(v * 100)}%`

/**
 * 你的自选押了什么：这几只票放在一起，是分散开了，还是同一个赌注。
 * 数字全部来自引擎，按最近一年每天的涨跌算；只描述过去，不预测。不足 3 只时不出结论。
 */
export default function ExposureCard() {
  const q = useWatchExposure()
  const d = q.data
  if (q.isLoading || q.isError || !d || d.watch_count === 0) return null
  if (!d.ready) {
    return (
      <section className="card watch-exp">
        <div className="card-title"><span>你的自选押了什么</span></div>
        <p className="muted">自选里能算的股票不足 {d.min} 只（刚上市或长期停牌的不算）。加到 {d.min} 只以上，这里会告诉你它们是分散开了，还是其实押在同一件事上。</p>
      </section>
    )
  }
  const items = d.items ?? []
  const sectors = d.sectors ?? []
  return (
    <section className="card watch-exp">
      <div className="card-title"><span>你的自选押了什么</span><span className="muted">按最近一年每天的涨跌算 · 说的是过去，不是预测</span></div>
      <p className="watch-exp-say">{d.summary}</p>
      <div className="watch-exp-facts">
        {d.corr != null && (
          <div>
            <small>同涨同跌的程度</small>
            <b className="num">{d.corr.toFixed(2)}</b>
            <span>{d.base_corr != null ? `全市场随便两只票平均是 ${d.base_corr.toFixed(2)}` : '1 是完全同步，0 是各走各的'}</span>
          </div>
        )}
        {d.calm != null && (
          <div>
            <small>放在一起，波动比单拿一只</small>
            <b className="num">小 {pct(Math.max(0, d.calm))}</b>
            <span>小得越多，说明分散得越开</span>
          </div>
        )}
        <div>
          <small>行业</small>
          <b>{sectors.slice(0, 3).map(s => `${s.name} ${s.n} 只`).join('、')}</b>
          <span>{sectors.length > 3 ? `还有 ${sectors.length - 3} 个行业` : `共 ${sectors.length} 个行业`}</span>
        </div>
      </div>
      {(d.crowded ?? []).length > 0 && (
        <p className="watch-exp-crowd">挤不挤：{d.crowded!.map(c => `${c.sector}（你有 ${c.n} 只）现在${c.level === 'hot' ? '很挤' : '偏挤'}，成交占全市场 ${(c.share * 100).toFixed(1)}%，比过去三年 ${pct(c.pos)} 的日子高`).join('；')}。
          {d.crowded!.some(c => c.level === 'hot') && '历史上行业挤到“很挤”之后的两三个月，多半跑不赢其他行业；不等于马上要跌。'}</p>
      )}
      {(d.famous ?? []).length > 0 && (
        <p className="watch-exp-crowd">人气：{d.famous!.map(s => `${s.name}排全市场第 ${s.rank}`).join('、')}，{d.famous!.length > 1 ? '都是' : '是'}最热的那一批。{d.lesson}。</p>
      )}
      <ul className="watch-exp-list">
        {items.map(i => (
          <li key={i.code}>
            <Link to={`/ask/stock?code=${i.code}`}>{i.name}</Link>
            <small title={i.external ? `还明显${i.external.corr > 0 ? '跟着' : '反着'}${i.external.name}走` : undefined}>{i.sector ?? '未分类'}{i.external && ` · ${i.external.corr > 0 ? '跟' : '反'}${i.external.name}`}</small>
            <ExposureBar shares={i.shares} legend={false} />
          </li>
        ))}
      </ul>
      <div className="exp-legend watch-exp-legend exp">
        <span><i className="market" />跟大盘</span><span><i className="small" />跟小盘股情绪</span><span><i className="industry" />跟行业</span><span><i className="own" />它自己的事</span>
      </div>
    </section>
  )
}
