import type { ExposureShares } from '../api/client'
import './ExposureBar.css'

const PARTS: { key: keyof ExposureShares; label: string }[] = [
  { key: 'market', label: '跟大盘' },
  { key: 'small', label: '跟小盘股情绪' },
  { key: 'industry', label: '跟行业' },
  { key: 'own', label: '它自己的事' },
]

/**
 * 吃哪碗饭：一根分成四段的横条。数字来自引擎（最近一年每天的涨跌），四段加起来是 100%。
 * 颜色只用来区分四段，和涨跌无关。legend=false 时只画条（自选里一行一只票用）。
 */
export default function ExposureBar({ shares, sector, legend = true }: { shares: ExposureShares; sector?: string | null; legend?: boolean }) {
  const parts = PARTS.map(p => ({ ...p, label: p.key === 'industry' && sector ? `跟${sector}行业` : p.label, v: shares[p.key] }))
  return (
    <div className="exp">
      <div className="exp-bar" role="img" aria-label={parts.map(p => `${p.label} ${Math.round(p.v * 100)}%`).join('，')}>
        {parts.map(p => p.v >= 0.005 && <i key={p.key} className={p.key} style={{ flex: p.v }} title={`${p.label} ${Math.round(p.v * 100)}%`} />)}
      </div>
      {legend && (
        <div className="exp-legend">
          {parts.map(p => <span key={p.key}><i className={p.key} />{p.label} <b className="num">{Math.round(p.v * 100)}%</b></span>)}
        </div>
      )}
    </div>
  )
}
