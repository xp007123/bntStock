import { Link } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import type { QuoteCard as Card } from '../../api/client'
import '../picks/picks.css'
import './quotes.css'

/** 选股页上和各个策略并排的一张卡：最近一份券商期权报价里，有几只票的报价不对劲。只有管理员看得到。 */
export default function QuoteCard({ c, full = false }: { c: Card; full?: boolean }) {
  const when = c.date ? `${c.date.slice(5)} · ${c.brokers} 家券商报价` : '还没有报价'
  return (
    <Link to="/picks/quotes" className={`card sc ${full ? 'full' : ''}`}>
      <div className="sc-top">
        <b>报价异常</b><span className="tag night">内部</span>
        <span className="sc-when">{when}</span>
      </div>
      {full && <p className="sc-tagline muted">每天几家券商发来的个股、ETF 场外期权报价，挑出报得不对劲的票：偏便宜、偏贵、突然涨价降价、几家报得差很多、停报新报。</p>}
      {c.date ? (
        <div className="sc-body">
          <div className="sc-title">{c.sector_alerts?.[0] ?? `${c.flagged} 只票报价有异常`}</div>
          {c.sector_alerts && c.sector_alerts.length > 1 && <p className="sc-tagline muted">{c.sector_alerts.slice(1).join('；')}</p>}
          <ul className="sc-stars">
            {c.stars.slice(0, full ? 5 : 3).map(x => (
              <li key={x.code}><span>{x.name}</span><i className={`qt-t-${x.type}`}>{x.label}</i></li>
            ))}
          </ul>
        </div>
      ) : <div className="sc-body"><div className="sc-title muted">还没有报价，进去上传一份</div></div>}
      <div className="sc-foot">
        <span className="sc-num"><b className="num">{c.codes.toLocaleString()}</b><span>只票有报价</span></span>
        {c.sector_alerts?.length ? <span className="sc-num"><b className="num">{c.flagged}</b><span>只有异常</span></span> : null}
        {full && <span className="sc-num"><b className="num">{c.marked}</b><span>只已标记</span></span>}
        <span className="sc-go">看异常<ArrowRight size={14} /></span>
      </div>
    </Link>
  )
}
