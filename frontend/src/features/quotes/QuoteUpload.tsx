import { useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { RefreshCw, Upload } from 'lucide-react'
import { ApiError, runQuoteJob, uploadQuoteFile, useQuoteJobs } from '../../api/client'
import './quotes.css'

/** 从文件名猜券商：先找已经传过的券商名；找不到就取日期前面那段，去掉“期权报价表”这类字。 */
export function guessBroker(filename: string, known: string[]): string {
  const hit = known.find(k => filename.includes(k))
  if (hit) return hit
  if (/额度|标的列表/.test(filename)) return ''          // 额度表的文件名里一般没有券商名，让人自己选
  const head = filename.replace(/\.xlsx?$/i, '').split(/\d{4}[-_.年]?\d{2}/)[0]
  return head.replace(/(个股及ETF)?(香草看涨)?(场外)?(期权)?(报价表|报价)?(_副本)?[\s_-]*$/g, '').trim()
}

/** 上传一份券商报价表或额度表。选文件时自动从文件名认券商和日期（认不出再手填）。 */
export function QuoteUpload({ known }: { known: string[] }) {
  const qc = useQueryClient()
  const file = useRef<HTMLInputElement>(null)
  const [broker, setBroker] = useState('')
  const [day, setDay] = useState('')
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null)
  const [busy, setBusy] = useState(false)

  function picked() {
    const f = file.current?.files?.[0]
    setMsg(null)
    if (f) setBroker(guessBroker(f.name, known))
  }
  async function upload() {
    const f = file.current?.files?.[0]
    if (!f) return setMsg({ ok: false, text: '先选一个 .xlsx 文件' })
    if (!broker.trim()) return setMsg({ ok: false, text: '写一下是哪家券商' })
    setBusy(true); setMsg(null)
    try {
      const r = await uploadQuoteFile(f, broker.trim(), day || undefined)
      const quota = r.quota ? `${r.quota.toLocaleString()} 只票的额度（分页：${(r.quota_sheets ?? []).join('、')}）` : ''
      setMsg({ ok: true, text: r.quota_only
        ? `${r.broker} ${r.date}：读到 ${quota}。${r.has_quotes ? '' : '这家这天还没有报价，等报价传上来就能用。'}`
        : `${r.broker} ${r.date}：读到 ${r.count.toLocaleString()} 条报价、${r.codes.toLocaleString()} 只票（读了分页：${r.sheets.join('、')}）${quota ? `；另外读到 ${quota}` : ''}` })
      if (file.current) file.current.value = ''
      setBroker(''); setDay('')
      qc.invalidateQueries({ queryKey: ['quotes'] })
    } catch (e) {
      setMsg({ ok: false, text: e instanceof ApiError ? e.message : '上传失败' })
    } finally { setBusy(false) }
  }
  return (
    <div className="qt-upload">
      <h3>上传 Excel</h3>
      <input ref={file} type="file" accept=".xlsx" aria-label="报价表文件" onChange={picked} />
      <input list="qt-brokers" value={broker} onChange={e => setBroker(e.target.value)} placeholder="哪家券商" aria-label="券商" />
      <datalist id="qt-brokers">{known.map(b => <option key={b} value={b} />)}</datalist>
      <input type="date" value={day} onChange={e => setDay(e.target.value)} aria-label="报价日" title="不填就从文件名里认" />
      <button className="btn primary" disabled={busy} onClick={upload}><Upload size={14} />{busy ? '读取中…' : '上传'}</button>
      <p className="muted small">选好文件会自动认出券商；日期不填就从文件名里认。同一家券商同一天再传一次会整份替换。</p>
      <p className="muted small">额度表（比如中金的“7095标的列表”）也从这里传：选同一家券商，报价和额度谁先传都行。不在额度表里的票算没有额度。</p>
      {msg && <p className={msg.ok ? 'small' : 'small error'}>{msg.text}</p>}
    </div>
  )
}

/** 飞书自动读、ETF 日线同步：最近一次的结果，以及手动跑一次。 */
export function QuoteJobs() {
  const qc = useQueryClient()
  const jobs = useQuoteJobs()
  async function run(what: 'feishu' | 'etf' | 'events') {
    await runQuoteJob(what)
    jobs.refetch()
    setTimeout(() => qc.invalidateQueries({ queryKey: ['quotes'] }), 15_000)
  }
  const fs = jobs.data?.feishu ?? []
  const etf = jobs.data?.etf
  const ev = jobs.data?.events
  const when = (at?: string) => (at ? at.slice(5, 16).replace('T', ' ') : '')
  return (
    <div className="qt-jobs">
      <h3>自动取数</h3>
      {fs.map(f => (
        <div key={f.broker} className="qt-job">
          <span><b>{f.broker}</b> 飞书“{f.sheet}”</span>
          <span className={f.ok === false ? 'error' : 'muted'}>{f.at ? `${when(f.at)} ${f.message}` : '这次启动后还没读过'}</span>
          <button className="btn" disabled={f.running} onClick={() => run('feishu')}><RefreshCw size={13} />{f.running ? '正在读' : '现在读飞书'}</button>
        </div>
      ))}
      <div className="qt-job">
        <span><b>ETF 日线</b> iFinD</span>
        <span className={etf?.ok === false ? 'error' : 'muted'}>
          {etf?.at ? `${when(etf.at)} ${etf.message}` : etf?.etfs ? `已有 ${etf.etfs} 只，到 ${etf.data_end}` : '还没同步过'}
        </span>
        <button className="btn" disabled={etf?.running} onClick={() => run('etf')}><RefreshCw size={13} />{etf?.running ? '同步中' : '现在同步'}</button>
      </div>
      <div className="qt-job">
        <span><b>解禁和公告</b> iFinD</span>
        <span className={ev?.ok === false ? 'error' : 'muted'}>{ev?.at ? `${when(ev.at)} ${ev.message}` : '这次启动后还没查过'}</span>
        <button className="btn" disabled={ev?.running} onClick={() => run('events')}><RefreshCw size={13} />{ev?.running ? '正在查' : '现在查'}</button>
      </div>
    </div>
  )
}
