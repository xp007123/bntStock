import { useEffect, useMemo, useRef, useState } from 'react'
import { CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react'
import './DatePicker.css'

const WEEK = ['一', '二', '三', '四', '五', '六', '日']
const pad = (n: number) => String(n).padStart(2, '0')

/**
 * 全站统一的日期选择：左右箭头一天天翻，点中间的日期打开月历。
 * 只有 days 里有数据的日子能点（别的日子是灰的），所以不会选到没内容的一天。
 * value 是现在选中的那天；busy 时在日期旁边转圈（数据还在路上）。
 */
export default function DatePicker({ value, days, onChange, label, busy, size = 'md', align = 'right' }: {
  value: string | null | undefined; days: string[]; onChange: (day: string) => void; label?: string; busy?: boolean; size?: 'sm' | 'md'; align?: 'left' | 'right'
}) {
  const sorted = useMemo(() => [...new Set(days)].sort(), [days])
  const has = useMemo(() => new Set(sorted), [sorted])
  const at = value ? sorted.indexOf(value) : -1
  const [open, setOpen] = useState(false)
  const [month, setMonth] = useState('')                 // 月历正在看的月份 'YYYY-MM'
  const box = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!open) return
    const out = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false) }
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('mousedown', out)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('mousedown', out); document.removeEventListener('keydown', esc) }
  }, [open])

  const toggle = () => { if (!open) setMonth((value ?? sorted[sorted.length - 1] ?? '').slice(0, 7)); setOpen(!open) }
  const pick = (day: string) => { setOpen(false); if (day !== value) onChange(day) }
  const first = sorted[0]?.slice(0, 7), last = sorted[sorted.length - 1]?.slice(0, 7)
  const shift = (n: number) => {
    const [y, m] = month.split('-').map(Number)
    const t = new Date(y, m - 1 + n, 1)
    setMonth(`${t.getFullYear()}-${pad(t.getMonth() + 1)}`)
  }
  const cells = useMemo(() => {
    if (!month) return []
    const [y, m] = month.split('-').map(Number)
    const lead = (new Date(y, m - 1, 1).getDay() + 6) % 7          // 周一排第一
    const n = new Date(y, m, 0).getDate()
    return [...Array<null>(lead).fill(null), ...Array.from({ length: n }, (_, i) => `${month}-${pad(i + 1)}`)]
  }, [month])

  return (
    <div className={`dp ${size}`} ref={box}>
      {label && <span className="dp-label">{label}</span>}
      <button type="button" className="dp-step" disabled={at <= 0} onClick={() => pick(sorted[at - 1])} aria-label="前一天"><ChevronLeft size={16} /></button>
      <button type="button" className="dp-value" onClick={toggle} aria-haspopup="dialog" aria-expanded={open} aria-label="选日期" disabled={!sorted.length}>
        <b className="num">{value ?? '—'}</b>{busy ? <i className="dp-spin" aria-label="读取中" /> : <CalendarDays size={15} />}
      </button>
      <button type="button" className="dp-step" disabled={at < 0 || at >= sorted.length - 1} onClick={() => pick(sorted[at + 1])} aria-label="后一天"><ChevronRight size={16} /></button>
      {open && (
        <div className={`dp-pop ${align}`} role="dialog" aria-label="选日期">
          <div className="dp-month">
            <button type="button" disabled={!first || month <= first} onClick={() => shift(-1)} aria-label="上个月"><ChevronLeft size={16} /></button>
            <b className="num">{month.slice(0, 4)} 年 {Number(month.slice(5))} 月</b>
            <button type="button" disabled={!last || month >= last} onClick={() => shift(1)} aria-label="下个月"><ChevronRight size={16} /></button>
          </div>
          <div className="dp-grid">
            {WEEK.map(w => <span key={w} className="dp-week">{w}</span>)}
            {cells.map((c, i) => c === null ? <span key={`e${i}`} />
              : <button type="button" key={c} className={`num${c === value ? ' on' : ''}`} disabled={!has.has(c)} onClick={() => pick(c)}>{Number(c.slice(8))}</button>)}
          </div>
          <div className="dp-foot">
            <span className="muted">灰色的日子没有数据</span>
            {sorted.length > 0 && value !== sorted[sorted.length - 1] && <button type="button" onClick={() => pick(sorted[sorted.length - 1])}>回到最新</button>}
          </div>
        </div>
      )}
    </div>
  )
}
