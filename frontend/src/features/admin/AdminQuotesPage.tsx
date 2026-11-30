import { Link } from 'react-router-dom'
import { useQueryClient } from '@tanstack/react-query'
import { ArrowRight, Pencil, Trash2 } from 'lucide-react'
import { ApiError, removeQuoteDay, renameQuoteBroker, useQuoteUploads } from '../../api/client'
import SubNav, { ADMIN_TABS } from '../../components/SubNav'
import { QuoteJobs, QuoteUpload } from '../quotes/QuoteUpload'
import '../quotes/quotes.css'
import './admin.css'

const today = () => new Date(Date.now() + 8 * 3600_000).toISOString().slice(0, 10)     // 北京时间的今天
const fmt = (iso: string) => new Date(iso).toLocaleString('zh-CN', { hour12: false, month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' })

/** 管理后台 · 券商报价：每天上传各家券商的报价表，看今天哪家还没传，删掉传错的。分析页在“选股 → 香草报价分析”。 */
export default function AdminQuotesPage() {
  const qc = useQueryClient()
  const uploads = useQuoteUploads()
  const items = uploads.data?.items ?? []
  const brokers = [...new Set(items.map(u => u.broker))]
  const known = [...new Set(items.filter(u => u.source === 'excel').map(u => u.broker))]
  const day = today()
  const last = (b: string) => items.filter(u => u.broker === b).map(u => u.date).sort().at(-1)

  async function remove(date: string, b: string) {
    if (!window.confirm(`删掉 ${b} ${date} 这份报价？删了要重新上传才能恢复。`)) return
    await removeQuoteDay(date, b)
    qc.invalidateQueries({ queryKey: ['quotes'] })
  }
  async function rename(b: string) {
    const name = window.prompt(`把“${b}”改成什么名字？这家所有日子的报价会一起改。`, b)?.trim()
    if (!name || name === b) return
    try { await renameQuoteBroker(b, name); qc.invalidateQueries({ queryKey: ['quotes'] }) }
    catch (e) { window.alert(e instanceof ApiError ? e.message : '没改成') }
  }
  return (
    <div className="admin quotes">
      <SubNav items={ADMIN_TABS} />
      <header className="pt-head">
        <h1>券商报价</h1>
        <p className="muted">每个交易日把各家券商发来的报价表传上来；飞书上的报价表系统会自动读。分析页在 <Link to="/picks/quotes">选股 → 香草报价分析<ArrowRight size={12} /></Link></p>
      </header>

      <section className="card">
        <div className="card-title">今天（{day}）</div>
        {brokers.length === 0 ? <p className="muted small">还没有传过报价。</p> : (
          <ul className="qt-admin-today">
            {brokers.map(b => {
              const done = last(b) === day
              return (
                <li key={b} className={done ? 'done' : 'missing'}>
                  <b>{b}</b><span>{done ? '已到' : `还没有，最近一份 ${last(b)?.slice(5) ?? '—'}`}</span>
                  <button className="icon-btn" title="改券商名" onClick={() => rename(b)}><Pencil size={13} /></button>
                </li>
              )
            })}
          </ul>
        )}
        <div className="qt-src-grid">
          <QuoteUpload known={known} />
          <QuoteJobs />
        </div>
      </section>

      <section className="card">
        <div className="card-title">最近传过的</div>
        <div className="table-wrap">
          <table className="admin-table">
            <thead><tr><th>报价日</th><th>券商</th><th>来源</th><th>条数</th><th>文件</th><th>谁传的</th><th>什么时候</th><th /></tr></thead>
            <tbody>
              {items.slice(0, 60).map(u => (
                <tr key={`${u.date}-${u.broker}`}>
                  <td>{u.date}</td><td><b>{u.broker}</b></td><td>{u.source === 'feishu' ? '飞书自动' : 'Excel'}</td>
                  <td>{u.count.toLocaleString()}</td><td className="muted small">{u.filename}</td>
                  <td>{u.uploaded_by ?? '—'}</td><td>{fmt(u.uploaded_at)}</td>
                  <td><button className="icon-btn" title="删掉这份" onClick={() => remove(u.date, u.broker)}><Trash2 size={14} /></button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {items.length === 0 && <div className="state">还没有。</div>}
      </section>
    </div>
  )
}
