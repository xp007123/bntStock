import { useState } from 'react'
import { Link } from 'react-router-dom'
import { ArrowRight, X } from 'lucide-react'
import { useIndexDaily, useIndices } from '../../api/client'
import KLineChart from '../../components/KLineChart'
import SubNav, { MARKET_TABS } from '../../components/SubNav'
import { fmtPct, fmtPrice, trendClass } from '../../lib/format'
import MoodCard from './MoodCard'
import './MarketPage.css'

/** 大盘：主体是“今天的情绪”复盘；主要指数收成下面一排小条，点一个才展开它的日 K。 */
export default function MarketPage() {
  const indices = useIndices()
  const [code, setCode] = useState<string | null>(null)        // 默认不展开
  const current = indices.data?.find(i => i.code === code)

  return (
    <div className="market">
      <SubNav items={MARKET_TABS} />
      <MoodCard />
      <section className="card idx fade-in">
        <div className="card-title">
          <span>主要指数 <span className="muted">点一个看它近一年的日 K</span></span>
        </div>
        {indices.isError ? <div className="state error">指数读取失败</div> : (
          <div className="idx-row">
            {(indices.data ?? []).map(i => (
              <button key={i.code} type="button" className={`idx-chip ${i.code === code ? 'on' : ''}`} onClick={() => setCode(i.code === code ? null : i.code)}
                      aria-pressed={i.code === code} title={`${i.name} ${fmtPrice(i.close)}`}>
                <span>{i.name}</span>
                <em className={`num ${trendClass(i.change)}`}>{fmtPct(i.change)}</em>
              </button>
            ))}
          </div>
        )}
        {code && <IndexChart code={code} name={current?.name ?? code} close={current?.close} onClose={() => setCode(null)} />}
      </section>
    </div>
  )
}

function IndexChart({ code, name, close, onClose }: { code: string; name: string; close?: number; onClose: () => void }) {
  const chart = useIndexDaily(code, 250)
  return (
    <div className="idx-chart fade-in">
      <div className="idx-chart-head">
        <span><b>{name}</b>{close != null && <span className="num">{fmtPrice(close)}</span>}<span className="muted">日 K · 近 1 年</span></span>
        <span className="idx-chart-act">
          <Link to={`/ask/index?code=${code}&h=21`} className="btn">问小四：{name}接下来 1 个月涨的可能<ArrowRight size={15} /></Link>
          <button type="button" className="idx-close" onClick={onClose} aria-label="收起"><X size={16} /></button>
        </span>
      </div>
      {chart.data ? <KLineChart bars={chart.data.bars} height={320} ariaLabel={`${name} 日 K 线`} /> : <div className="state">读取中…</div>}
    </div>
  )
}
