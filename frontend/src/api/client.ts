import { keepPreviousData, useQuery } from '@tanstack/react-query'

export class ApiError extends Error {
  constructor(public status: number, message: string, public field?: string) { super(message) }
}

/** 会话失效（401）时的全局处理，由应用设置为跳转登录页。 */
let onUnauthorized: (() => void) | null = null
export const setUnauthorizedHandler = (fn: () => void) => { onUnauthorized = fn }

async function request<T>(method: 'GET' | 'POST', path: string, params?: Record<string, string | number | undefined>, body?: unknown): Promise<T> {
  const query = params
    ? '?' + new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== '').map(([k, v]) => [k, String(v)])).toString()
    : ''
  const res = await fetch(`/api${path}${query}`, {
    method,
    credentials: 'same-origin',
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : undefined,
    body: body !== undefined ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    let message = res.statusText
    let field: string | undefined
    try {
      const detail = (await res.json()).detail
      if (typeof detail === 'string') message = detail
      else if (detail?.message) { message = detail.message; field = detail.field }
    } catch { /* 非 JSON 错误体 */ }
    if (res.status === 401 && !path.startsWith('/auth/')) onUnauthorized?.()
    throw new ApiError(res.status, message, field)
  }
  return res.json() as Promise<T>
}

const get = <T,>(path: string, params?: Record<string, string | number | undefined>) => request<T>('GET', path, params)
const post = <T,>(path: string, body: unknown) => request<T>('POST', path, undefined, body)

// ---------------------------------------------------------------- 账号

export type Me = { id: number; username: string; phone: string; status: string; is_admin: boolean }

export const useMe = () =>
  useQuery({ queryKey: ['me'], queryFn: () => get<Me>('/auth/me'), retry: false, staleTime: 5 * 60_000 })

export const login = (account: string, password: string) => post<Me>('/auth/login', { account, password })
export const register = (body: { username: string; phone: string; password: string; confirm: string }) =>
  post<{ status: string; message: string }>('/auth/register', body)
export const logout = () => post<{ ok: boolean }>('/auth/logout', {})

export type AdminUser = {
  id: number; username: string; phone: string; status: 'pending' | 'active' | 'rejected' | 'disabled'; is_admin: boolean
  created_at: string; reviewed_at: string | null; review_note: string | null; last_login_at: string | null
}
export const useAdminUsers = (status?: string) =>
  useQuery({ queryKey: ['admin-users', status], queryFn: () => get<{ counts: Record<string, number>; items: AdminUser[] }>('/admin/users', { status }) })
export const setUserStatus = (id: number, status: 'active' | 'rejected' | 'disabled', note?: string) =>
  post<Me>(`/admin/users/${id}/status`, { status, note })
export const resetUserPassword = (id: number, password: string) => post<{ ok: boolean }>(`/admin/users/${id}/password`, { password })

export type SyncStatus = {
  state: 'never' | 'running' | 'ok' | 'check_failed' | 'error' | 'busy'
  schedule: string | null; started_at?: string; finished_at?: string; message?: string
  result?: { status: string; id?: string; data_end?: string; counts?: Record<string, number>; elapsed?: number }
}
export const useSyncStatus = () =>
  useQuery({ queryKey: ['sync-status'], queryFn: () => get<SyncStatus>('/admin/data/sync-status'),
             refetchInterval: q => (q.state.data?.state === 'running' ? 3000 : false) })
export const runSync = () => post<{ state: string }>('/admin/data/sync', {})

export type DataVersion = {
  id: string
  market_version: string
  data_end: string
  created_at: string
  source: string
  counts: Record<string, number>
  adjustment: string
}

export type SecurityHit = { code: string; name: string; sector: string | null; last_date: string }
export type Security = SecurityHit & { exchange: string; first_date: string; rows: number; data_version: string }

export type Bar = {
  date: string
  open: number
  high: number
  low: number
  close: number
  prev_close?: number
  volume: number
  amount: number
}
export type Adjust = 'qfq' | 'hfq' | 'none'
export type DailyResponse = { code: string; name: string; adjust?: Adjust; data_version: string; bars: Bar[] }
export type IndexQuote = { code: string; name: string; close: number; date: string; change: number | null }

export const useDataVersion = () =>
  useQuery({ queryKey: ['data-version'], queryFn: () => get<DataVersion>('/data/version'), staleTime: 60_000 })

export const useSecuritySearch = (q: string) =>
  useQuery({
    queryKey: ['securities', q],
    queryFn: () => get<SecurityHit[]>('/securities', { q, limit: 12 }),
    enabled: q.trim().length > 0,
    placeholderData: keepPreviousData,
  })

export const useSecurity = (code: string) =>
  useQuery({ queryKey: ['security', code], queryFn: () => get<Security>(`/securities/${code}`), retry: false })

export const useDaily = (code: string, adjust: Adjust, limit?: number) =>
  useQuery({
    queryKey: ['daily', code, adjust, limit],
    queryFn: () => get<DailyResponse>(`/securities/${code}/daily`, { adjust, limit }),
    placeholderData: keepPreviousData,
    retry: false,
  })

export const useIndices = () => useQuery({ queryKey: ['indices'], queryFn: () => get<IndexQuote[]>('/indices') })

export const useIndexDaily = (code: string, limit?: number) =>
  useQuery({
    queryKey: ['index-daily', code, limit],
    queryFn: () => get<DailyResponse>(`/indices/${code}/daily`, { limit }),
    placeholderData: keepPreviousData,
  })

// ---------------------------------------------------------------- 形态测试

export type Expr = number | { field: string } | { fn: string; x?: Expr; y?: Expr; n?: number; k?: number }
export type Condition = { label: string; left: Expr; op: string; right: Expr }
export type Rule = {
  name: string
  description?: string
  conditions: Condition[]
  cooldown?: number
  min_bars?: number
  exclude_st?: boolean
  markets?: string[]
  horizons?: number[]
  start?: string
  asof?: string
}
export type Templates = { templates: Rule[]; defaults: Partial<Rule>; fields: string[]; functions: string[]; operators: string[] }
export type JobStatus = 'queued' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted'
export type Job = {
  id: string
  name: string
  status: JobStatus
  progress: number
  done: number
  total: number
  selected_count: number
  event_count: number
  message: string
  created: string
  elapsed?: number
  data_version: string
  data_end: string
  rule: Rule
  rule_hash: string
  reused?: boolean
  comparison_base?: string
  comparison_change?: { action: 'add' | 'remove'; index?: number; condition: Condition }
  rerun_of?: string
  library_save?: { conditions_added: number; warnings: string[] }
}
export type JobListItem = Omit<Job, 'rule'> & { conditions: number }
export type SummaryRow = {
  horizon: number; valid: number; unavailable: number; win_rate: number | null; mean: number | null; median: number | null
  p10: number | null; p90: number | null; excess_mean: number | null; excess_n: number
}
export type YearRow = { year: string; horizon: number; valid: number; mean: number | null; win_rate: number | null }
export type Reason = { label: string; op: string; left: number | null; right: number | null; passed?: boolean }
export type Selected = { code: string; name: string; sector: string; date: string; price: number; change: number; amount: number; reasons: Reason[] }
export type StudyEvent = { code: string; name: string; date: string; price: number; returns: Record<string, number | null> }
export type StudyResult = {
  data_version: string; rule: Rule; summary: SummaryRow[]; years: YearRow[]; selected: Selected[]; errors: { code: string; error: string }[]
  raw_signals: number; deduplicated_events: number; stocks: number; scanned: number; elapsed: number; event_total: number
  method: string; reference: string; limitations: string[]
}
export type Explain = { code: string; signal_dates: string[]; date: string; conditions: Reason[]; eligible: boolean; passed: boolean }

export const useTemplates = () =>
  useQuery({ queryKey: ['pattern-templates'], queryFn: () => get<Templates>('/patterns/templates'), staleTime: Infinity })

export const useJobs = () =>
  useQuery({
    queryKey: ['pattern-jobs'],
    queryFn: () => get<JobListItem[]>('/patterns/jobs'),
    refetchInterval: q => (q.state.data?.some(j => j.status === 'queued' || j.status === 'running') ? 1500 : false),
  })

export const useJob = (id: string) =>
  useQuery({
    queryKey: ['pattern-job', id],
    queryFn: () => get<Job>(`/patterns/jobs/${id}`),
    refetchInterval: q => (q.state.data && ['queued', 'running'].includes(q.state.data.status) ? 1000 : false),
    retry: false,
  })

export const useJobResult = (id: string, enabled: boolean) =>
  useQuery({ queryKey: ['pattern-result', id], queryFn: () => get<StudyResult>(`/patterns/jobs/${id}/result`), enabled, staleTime: Infinity })

export type EventSort = 'date' | 'typical' | 'best' | 'worst'
export const useJobEvents = (id: string, page: number, sort: EventSort, horizon: number, pageSize = 20) =>
  useQuery({
    queryKey: ['pattern-events', id, page, sort, horizon],
    queryFn: () => get<{ total: number; items: StudyEvent[] }>(`/patterns/jobs/${id}/events`, { offset: page * pageSize, limit: pageSize, sort, horizon }),
    placeholderData: keepPreviousData,
    staleTime: Infinity,
  })

export const useExplain = (id: string, code: string | null, date?: string) =>
  useQuery({
    queryKey: ['pattern-explain', id, code, date],
    queryFn: () => get<Explain>(`/patterns/jobs/${id}/explain/${code}`, { date }),
    enabled: !!code,
    retry: false,
    staleTime: Infinity,
  })

export const submitJob = (rule: Rule) => post<Job>('/patterns/jobs', { rule })
export const cancelJob = (id: string) => post<Job>(`/patterns/jobs/${id}/cancel`, {})

// ---------------------------------------------------------------- 增减条件、对比、条件库

export type LibraryModule = { key: string; name: string; category: string; condition: Condition; note: string; aliases: string[] }
export type Library = {
  categories: string[]
  modules: LibraryModule[]
  conditions: { id: number; name: string; condition: Condition; source_job: string | null }[]
  patterns: { id: number; name: string; rule: Rule; last_job: string | null; updated_at: string }[]
}
export const useLibrary = () => useQuery({ queryKey: ['pattern-library'], queryFn: () => get<Library>('/patterns/library') })
export const removeLibraryItem = (kind: 'conditions' | 'patterns', id: number) => post<Library>(`/patterns/library/${kind}/${id}/remove`, {})

export type VariantChange = { action: 'remove'; index: number } | { action: 'add'; condition: Condition }
export const variantJob = (id: string, change: VariantChange) => post<Job>(`/patterns/jobs/${id}/variant`, change)
export const rerunJob = (id: string) => post<Job>(`/patterns/jobs/${id}/rerun`, {})

export type CompareSide = {
  id: string; name: string; rule: Rule; data_version: string; data_end: string; summary: SummaryRow[]; years: YearRow[]
  events: number; stocks: number; selected: number; change?: Job['comparison_change']
}
export type Comparison = {
  left: CompareSide; right: CompareSide; comparable: boolean; differences: string[]
  common_conditions: Condition[]; only_left: Condition[]; only_right: Condition[]
  overlap: { common: number; only_left: number; only_right: number }; note: string
}
export const useCompare = (left: string, right: string) =>
  useQuery({ queryKey: ['pattern-compare', left, right], queryFn: () => get<Comparison>('/patterns/compare', { left, right }),
             enabled: !!left && !!right, retry: false, staleTime: Infinity })

// ---------------------------------------------------------------- 财务与估值

export type FinancialReport = {
  date: string; published: string; format: string | null; source: string
  values: Record<string, number | null>; yoy: Record<string, number | null>
}
export type Financials = {
  code: string; available: boolean; asof: string; data_version: string; price_date?: string; close?: number | null
  valuation: { total_mcap: number | null; float_mcap: number | null; pe_ttm: number | null; ttm_loss: boolean; pb: number | null
               debt_ratio: number | null; total_shares: number | null; float_shares: number | null } | null
  ttm_profit: number | null; annual_profit: number | null; reports: FinancialReport[]
  fields: Record<'income' | 'balance' | 'cashflow', { label: string; key: string; unit: string }[]>
}
export const useFinancials = (code: string) =>
  useQuery({ queryKey: ['financials', code], queryFn: () => get<Financials>(`/securities/${code}/financials`), retry: false, staleTime: 10 * 60_000 })

// ---------------------------------------------------------------- 问个股 / 问期权 / 我的判断

export type DistStats = {
  n: number; up_prob: number; mean: number; median: number; p10: number; p90: number
  breakeven_prob?: number; payoff_mean?: number; payoff_p10?: number; payoff_p90?: number
  zones: Record<string, number>
  histogram: { from: number; to: number; n: number }[]
}
export type AskKind = 'stock' | 'option' | 'index'
type UpsideLevel = { median: number; p80: number; p90: number; over_fee: number }
/** 问期权的上涨预期：到期涨多少、（持有满 5 天后可以平仓）中途最高到过多少、每一档涨幅有多大可能、花 1 块期权费拿回几块 */
export type Upside = {
  end: UpsideLevel; peak: UpsideLevel | null; ladder: { x: number; end: number; peak?: number }[]
  back: { typical: number; good: number; peak_typical: number | null }
}
export type Checkup = {
  code: string; name: string
  horizons: { horizon: number; label: string; prob: number; base: number; median: number; p10: number; p90: number; low: number; high: number; close: number }[]
  items: { tool: string; text: string; card: RoomCard }[]
}
export type Answer = {
  kind: AskKind; code: string; name: string; horizon: number; fee: number | null; asof: string; close: number
  data_version: string; question: string; tone: 'good' | 'bad' | 'same'; price?: string
  verdict: { label: string; value: number; dots: number; plain: string; note: string }
  /** 问期权的主结论：能涨多少（verdict 仍是到期回本的概率，封存按它揭晓） */
  upside_verdict?: { label: string; value: number; dots: number; dots_caption: string; plain: string; note: string }
  facts: { label: string; value: number; note: string }[]
  voice: string
  evidence: { role: string; text: string; source: string }[]
  pending_evidence: string[]
  analysis: {
    state: { r20: number; pos60: number; vol20: number; vol_percentile: number }
    sample_range: [string, string]; all: DistStats; similar: DistStats; similar_k: number; method: string
    /** 每个相似的起点：[日期, 之后 N 个交易日的涨跌]，按日期排序 */
    similar_points: [string, number][]
    upside?: { lock: number; similar: Upside; all: Upside } | null
    /** 期权费 1%–15% 各自的回本比例（只有问期权时有） */
    fee_curve: { fee: number; similar: number; all: number; payoff_mean: number }[] | null
  }
}
export const useCheckup = (code: string) =>
  useQuery({ queryKey: ['ask', 'checkup', code], queryFn: () => get<Checkup>('/ask/checkup', { code }), enabled: !!code, staleTime: 60_000, retry: false })
export const useMarketEnv = () =>
  useQuery({ queryKey: ['ask', 'market-env'], queryFn: () => get<{ items: Checkup['items'] }>('/ask/market-env'), staleTime: 60_000, retry: false })
export const useAsk = (kind: AskKind, code: string, horizon: number, fee?: number) =>
  useQuery({
    queryKey: ['ask', kind, code, horizon, fee],
    queryFn: () => get<Answer>(`/ask/${kind}`, { code, horizon, fee }),
    enabled: !!code && (kind !== 'option' || !!fee),
    retry: false,
    staleTime: 10 * 60_000,
  })

/** 封存时用户自己的看法：会涨（期权：能回本）/ 不会 / 听小四的 */
export type Stance = 'yes' | 'no' | 'follow'
export type Judgment = {
  id: number; kind: AskKind; code: string; name: string; horizon: number; fee: number | null; asof: string
  data_version: string; question: string; status: 'sealed' | 'settled'; due_estimate: string; created_at: string; settled_at: string | null
  prediction: { prob: number; base_prob: number; mean: number; p10: number; p90: number; median: number; plain: string; voice: string
                price?: string | null; close: number; similar_n: number; elapsed?: number; stance?: Stance | null }
  outcome: null | { done: boolean; return: number; hit: boolean; payoff: number | null; position: string; start_date: string; end_date: string
                    start_close: number; end_close: number; path: number[] }
}
export type JudgmentRecord = {
  settled: number; hits?: number; hit_rate?: number; expected_rate?: number
  /** 自己表过态的那些：我说对几次、同一批里小四的倾向对几次、意见不同几次、其中我对几次 */
  own?: { n: number; right: number; xiaosi_right: number; differ: number; differ_right: number }
}
export const sealJudgment = (body: { kind: AskKind; code: string; horizon: number; fee?: number; stance?: Stance }) => post<Judgment>('/judgments', body)
export const useJudgments = () =>
  useQuery({ queryKey: ['judgments'], queryFn: () => get<{ items: Judgment[]; record: JudgmentRecord }>('/judgments') })
export const useJudgment = (id: string) =>
  useQuery({ queryKey: ['judgment', id], queryFn: () => get<Judgment>(`/judgments/${id}`), retry: false })

export type Series = { code: string; name: string; dates: string[]; close: number[]; data_version: string }
export const useSeries = (code: string, index = false) =>
  useQuery({ queryKey: ['series', code, index], queryFn: () => get<Series>('/ask/series', { code, index: index ? 'true' : undefined }),
             enabled: !!code, staleTime: 10 * 60_000 })

export type AskComparison = { horizon: number; asof: string; data_version: string; items: [Answer, Answer]; question: string; voice: string; lead: string | null }
export const useAskCompare = (a: string, b: string, horizon: number) =>
  useQuery({ queryKey: ['ask-compare', a, b, horizon], queryFn: () => get<AskComparison>('/ask/compare', { a, b, horizon }),
             enabled: !!a && !!b, retry: false, staleTime: 10 * 60_000 })

// ---------------------------------------------------------------- 自选股

export type WatchItem = {
  code: string; name: string; date: string | null; close: number | null; change: number | null; horizon: number
  /** 和现在相似的时候，之后 horizon 个交易日在涨的比例；base_prob 是不挑时候的比例 */
  prob: number | null; base_prob: number | null; similar_n: number | null; note: string | null
}
export type WatchlistView = { items: WatchItem[]; horizon: number; data_end: string; data_version: string }
export const useWatchlist = () => useQuery({ queryKey: ['watchlist'], queryFn: () => get<WatchlistView>('/watchlist') })
export const addWatch = (code: string) => post<WatchlistView>(`/watchlist/${code}`, {})
export const removeWatch = (code: string) => post<WatchlistView>(`/watchlist/${code}/remove`, {})

// ---------------------------------------------------------------- 方法库（内置模板，系统统一算好）

export type Method = {
  index: number; name: string; description: string; conditions: number
  status: JobStatus | 'unavailable'; job?: string; progress?: number; data_end?: string; message?: string
  summary?: SummaryRow[]; years?: YearRow[]; events?: number; selected?: number
}
export const useMethods = () =>
  useQuery({
    queryKey: ['pattern-methods'], queryFn: () => get<{ methods: Method[] }>('/patterns/methods'),
    refetchInterval: q => (q.state.data?.methods.some(m => m.status === 'queued' || m.status === 'running') ? 3000 : false),
  })

// ---------------------------------------------------------------- 今天的情绪

export type MoodState = 'hot' | 'split' | 'ebb' | 'ice' | 'quiet' | 'normal'
export type MoodBoard = { name: string; zt: number; n: number; median: number }
/** 一行判断：say / detail 给人读；value 短数值、pos 在历史里的位置（0–1）、tilt 偏向（−1…1）、ends 轨道两头各是什么，给页面画图。老快照里没有后四样。 */
export type MoodLine = { key: string; label: string; say: string; detail: string; value?: string; pos?: number | null; tilt?: number | null; ends?: [string, string]; grade?: number | null; short?: string | null }
export type Mood = {
  date: string; latest: string; is_latest: boolean; frozen: boolean; available: string[]
  money_word?: string | null; money?: MoodLine[]; gist?: { now: string | null; slow: string | null }
  state: MoodState | null; state_name: string | null; summary: string; earn: number | null; lose: number | null
  facts: { zt: number; dt: number; bomb: number | null; relay: number | null; promo: number | null; burn: number | null; up: number; n: number; median: number | null }
  ladder: { height: number; first: number; levels: Record<string, number>; stocks: { code: string; name: string; streak: number }[] }
  themes: {
    level: string; concepts: (MoodBoard & { also: string[]; days: number; pct?: number | null; pct20?: number | null })[]; covered?: number | null
    industries: MoodBoard[]; breadth: number | null; groups: number; best: MoodBoard[]; worst: MoodBoard[]
  } | null
  heat?: { late: boolean; lesson: string; stocks: { code: string; name: string; rank: number; prev: number | null; pct: number | null }[] } | null
  angles: MoodLine[]
  after: { n: number; burn: number | null; base_burn: number | null; relay: number | null; base_relay: number | null }
  strip: { date: string; state: MoodState | null; earn: number | null; lose: number | null; zt: number; dt: number }[]
}
/** date 不给是最新一天；给了就是回看那一天（只能是最近 30 个交易日）。切换日期时先留着上一份，不闪。 */
export const useMood = (date?: string) =>
  useQuery({ queryKey: ['market', 'mood', date ?? 'latest'], queryFn: () => get<Mood>('/market/mood', date ? { date } : undefined), staleTime: 5 * 60_000, retry: false, placeholderData: keepPreviousData })

// ---------------------------------------------------------------- 自选押了什么

/** 四块加起来是 1：跟着大盘、跟着小盘股情绪、跟着行业、它自己的事。按最近一年每天的涨跌算。 */
export type ExposureShares = { market: number; small: number; industry: number; own: number }
export type WatchExposure = {
  ready: boolean; watch_count: number; n: number; min: number
  items?: { code: string; name: string; sector: string | null; shares: ExposureShares; beta: number; small: number; external?: { name: string; corr: number; move?: number | null } | null }[]
  sectors?: { name: string; n: number; stocks: string[] }[]
  crowded?: { sector: string; n: number; level: 'hot' | 'warm'; pos: number; share: number }[]
  famous?: { name: string; rank: number }[]; lesson?: string | null
  corr?: number | null; base_corr?: number | null; calm?: number | null
  beta?: number; small?: number; style?: string; level?: 'same' | 'close' | 'spread' | null; summary?: string
}
export const useWatchExposure = () =>
  useQuery({ queryKey: ['watch-exposure'], queryFn: () => get<WatchExposure>('/watchlist/exposure'), staleTime: 60_000, retry: false })

// ---------------------------------------------------------------- 自选 × 方法库

export type SignalHit = {
  index: number; method: string; description: string; job: string; date: string; price: number; change: number
  reasons: Reason[]; history: SummaryRow | null; events: number | null
}
export type Signals = {
  items: { code: string; name: string; hits: SignalHit[] }[]; quiet: string[]; watch_count: number
  methods_total: number; methods_ready: number; data_end: string | null
}
export const useSignals = () =>
  useQuery({
    queryKey: ['watch-signals'], queryFn: () => get<Signals>('/watchlist/signals'),
    refetchInterval: q => (q.state.data && q.state.data.methods_ready < q.state.data.methods_total ? 5000 : false),
  })

// ---------------------------------------------------------------- 群聊（见 docs/群聊-需求与架构.md）

export type Persona = {
  id: string; name: string; title: string; lens: string; tagline: string; role: 'guest' | 'host'; color: string
  /** 人物卡上的三行短介绍（可能为空：后台新建的角色没填）和天然的对手 */
  /** 概要简介：这个人是谁、凭什么值得听 */
  bio: string
  hold: string; ask: string; never: string; rivals: string[]
  /** 装了“深聊包”（完整版的思维方式），可以一对一深聊 */
  deep: boolean
  beliefs: string[]; asks: string[]; avoids: string[]; lines: string[]; version: number; disclaimer: string
  /** 个人主页的内容（写在角色卡的“主页：”几节里）：三件真事、哪些问题找他/别找他、一段真实对话。没写就是 null */
  home: null | {
    deeds: { when: string; title: string; story: string; lesson: string }[]
    yes: { q: string; a: string }[]
    no: { q: string; a: string; to: string }[]
    /** who：user 用户 / me 这位角色自己 / 其他角色的 id */
    talk: { where: string; turns: { who: string; text: string }[]; notes: { title: string; text: string }[] }
  }
}
export type PersonaList = { available: boolean; host: Persona; items: Persona[]; default: string[]; disclaimer: string }
export const usePersonas = () => useQuery({ queryKey: ['personas'], queryFn: () => get<PersonaList>('/personas'), staleTime: 60_000 })

/** 数据卡：角色查了数据时挂在消息下面，内容由后端按引擎结果给，不是模型写的 */
export type RoomCard = { type: 'outlook' | 'recent' | 'financials' | 'option' | 'compare' | 'methods' | 'picks' | 'minutes' | 'limitup' | 'sector' | 'live' | 'concepts' | 'flow' | 'boards' | 'valuation' | 'news' | 'lockup' | 'dragon' | 'hot' | 'forecast' | 'market' | 'overseas' | 'breadth' | 'exposure' | 'mood' } & Record<string, any>
/** 纪要卡：每个人的 quote 是他在群里的原话，data 是当时查到的原文；since 是纪要之后到现在的涨跌（还没有新行情时为空）。 */
export type Minutes = {
  type: 'minutes'; code: string; name: string; asof?: string; close?: number
  stances: { persona_id: string; name: string; stance: '看多' | '看空' | '再等等' | null; quote: string; seq: number }[]
  split: string | null; data: string | null; since?: { days: number; date: string; ret: number } | null
}
export type RoomMessage = {
  seq: number; role: 'host' | 'guest' | 'user' | 'system'; persona_id: string | null; name: string; text: string
  reply_to: number | null; cards: RoomCard[]; action?: string | null; created_at: string | null
}
export type RoomInfo = {
  id: number; title: string; topic: { kind: string; code: string; name: string; mode?: 'deep' }; members: string[]
  status: 'idle' | 'playing' | 'interrupted'; created_at: string; updated_at: string
}
export type RoomDetail = RoomInfo & { messages: RoomMessage[]; playing: boolean }
export type RoomListItem = RoomInfo & { last: { name: string; text: string } | null; count: number }
export type RoomEvent =
  | { type: 'message'; message: RoomMessage }
  | { type: 'typing'; persona: string; name: string }
  | { type: 'delta'; persona: string; text: string }
  | { type: 'skipped'; persona: string }
  | { type: 'status'; status: string }
  | { type: 'scene_end'; status: string; limit?: boolean }
  | { type: 'members'; members: string[] }

export const usePersonaRecent = (id: string) =>
  useQuery({ queryKey: ['personas', id, 'recent'], enabled: !!id, staleTime: 30_000,
             queryFn: () => get<{ items: { room_id: number; seq: number; text: string; title: string; created_at: string }[]; said: number; stocks: number }>(`/personas/${id}/recent`) })
/** mode: 'deep' = 和一位角色一对一深聊（members 只能有他一个，且他要有深聊包） */
export const openRoom = (code: string, members?: string[], mode?: 'deep') => post<{ id: number }>('/rooms', { code, members, mode })
export const useRooms = () => useQuery({ queryKey: ['rooms'], queryFn: () => get<{ items: RoomListItem[] }>('/rooms'), staleTime: 0 })
export const getRoom = (id: number | string) => get<RoomDetail>(`/rooms/${id}`)
export const sayInRoom = (id: number | string, text: string) => post<{ ok: boolean }>(`/rooms/${id}/say`, { text })
export const continueRoom = (id: number | string) => post<{ ok: boolean }>(`/rooms/${id}/continue`, {})
export const askMinutes = (id: number | string) => post<{ ok: boolean }>(`/rooms/${id}/minutes`, {})
export const setRoomMembers = (id: number | string, change: { add?: string; remove?: string }) => post<{ members: string[] }>(`/rooms/${id}/members`, change)

// ---- 管理端 · 角色管理
/** 深聊包的概况。style：persona 人物型（包里就是完整人设）/ framework 方法型（口吻用角色卡，方法用包里的框架） */
export type DeepPack = {
  style: 'persona' | 'framework'; chars: number; enabled: boolean; sections: string[]
  source: { repo?: string; path?: string; version?: string; license?: string; fetched?: string }
  references: { name: string; chars: number }[]; body?: string
}
export type DeepTry = {
  ok: boolean; note?: string; stock?: string
  turns?: { role: string; name: string; text: string; data: string[] }[]
  usage?: { seconds: number; calls: number; prompt_tokens: number; cached_tokens: number; completion_tokens: number }
}
export type AdminPersona = Persona & { enabled: boolean; in_default: boolean; sort: number; builtin: boolean; custom: boolean; saved_versions: number; deep_pack: DeepPack | null }
export type AdminPersonaDetail = AdminPersona & {
  content: string; builtin_version: number | null
  versions: { version: number; note: string | null; created_at: string; created_by: number | null }[]
}
export type AdminPersonaList = { items: AdminPersona[]; tools: { name: string; description: string }[]; template: string; available: boolean }
export const useAdminPersonas = () => useQuery({ queryKey: ['admin-personas'], queryFn: () => get<AdminPersonaList>('/admin/personas'), staleTime: 0 })
export const getAdminPersona = (id: string) => get<AdminPersonaDetail>(`/admin/personas/${id}`)
export const getPersonaVersion = (id: string, version: number) => get<{ version: number; content: string }>(`/admin/personas/${id}/versions/${version}`)
export const savePersona = (id: string | null, content: string, note: string) =>
  post<AdminPersonaDetail>(id ? `/admin/personas/${id}/versions` : '/admin/personas', { content, note })
export const switchPersonaVersion = (id: string, version: number | null) => post<AdminPersonaDetail>(`/admin/personas/${id}/use`, { version })
export const configurePersona = (id: string, s: { enabled?: boolean; in_default?: boolean; sort?: number }) => post<AdminPersonaDetail>(`/admin/personas/${id}/settings`, s)
export const getDeepPack = (id: string) => get<DeepPack>(`/admin/personas/${id}/deep`)
export const setDeepEnabled = (id: string, enabled: boolean) => post<DeepPack>(`/admin/personas/${id}/deep`, { enabled })
export const tryDeep = (id: string, code: string, say = '') => post<DeepTry>(`/admin/personas/${id}/deep/try`, { code, say })
export const tryPersona = (content: string, code: string, cue = '') =>
  post<{ ok: boolean; text: string; note?: string; data?: string[]; stock?: string; seconds?: number }>('/admin/personas/try', { content, code, cue })

// ---------------------------------------------------------------- 选股名单

/** record：策略页第二页放什么。stats = 名单的历史统计；sim = 仿真模拟盘 */
export type PickStrategy = { id: string; name: string; alias: string; publish_at: string; tagline: string; record: 'stats' | 'sim'; record_label: string }
export type PickHeadline = {
  days: number; start: string; end: string; sealed_rate: number; market_sealed_rate: number | null; any_sealed_rate: number; top1_sealed_rate: number | null
}
export type PickItem = {
  rank: number; code: string; name: string; board: string | null; auction_pct: number | null; limit_price: number | null
  open: number | null; close: number | null; open_pct: number | null; day_pct: number | null; intraday: number | null
  sealed: boolean | null; touched: boolean | null; next_open_ret: number | null; next_date: string | null; settled: boolean
  /** 今天的名单在收盘行情到之前：实时行情，以及此刻是不是封着板 */
  live?: { latest: number; change: number | null; time: string | null; sealed: boolean; touched: boolean }
  /** 趋势类名单：入选价（当天开盘价）、入选后过了几个交易日、期间最高（最多看 follow_days 天）、连续入选第几天 */
  pick_price?: number | null; since_days?: number | null; since_max?: number | null; streak?: number | null
  /** 入选了，但按策略的规矩这一天不开仓（原因不对外） */
  no_open?: boolean
}
export type PickBest = { code: string; name: string; date: string; days: number; max: number }
/** 当天入选了多少只、算偏冷还是偏热；history：历史上这一档的日子，之后 20 个交易日那批票整体上涨的占多少 */
export type PickHeat = { count: number; level: 'cold' | 'normal' | 'hot'; history: { days: number; up_rate: number } | null }
export type PickDay = {
  strategy: PickStrategy; date: string | null; items: PickItem[]; days: string[]; data_end: string; today: string; is_today: boolean; settled: boolean; live_time?: string | null
  /** 趋势类：最多跟踪几个交易日；近一个月入选过的票里，入选以来涨得最好的几只 */
  follow_days?: number; best?: PickBest[]; heat?: PickHeat | null
  /** 这一天入选的票里，策略会开仓的有几只 */
  open_count?: number
}
export type PickBlock = {
  n: number; sealed_rate: number; touched_rate: number; open_pct_median: number; intraday_mean: number; intraday_median: number
  intraday_win: number; day_up_rate: number; next_open_mean: number | null; next_open_win: number | null
}
export type PickBase = { n: number; sealed_rate: number; touched_rate: number; intraday_mean: number; intraday_win: number }
export type PickStats = {
  strategy: PickStrategy
  highlights: PickHighlight[]
  range: { start: string; end: string; days: number; n: number } | null
  overall: PickBlock
  recent: (PickBlock & { days: number; start: string }) | null
  per_day: { any_sealed_rate: number; sealed_mean: number; up_day_rate: number }
  by_rank: (PickBlock & { label: string })[]
  by_board: (PickBlock & { label: string })[]
  by_month: (PickBlock & { label: string })[]
  baseline: { market: PickBase | null; same_gap: PickBase | null }
}
/** 仿真模拟盘：按平台的买卖规则在历史行情上模拟交易的每日净值（起点为 1）。不是实盘。 */
export type PickSim = {
  kind: 'sim'; label: string; start: string; end: string; days: number
  summary: { total_return: number; annualized: number; max_drawdown: number; sharpe: number; profit_factor: number }
  costs: { buy_premium: number; slippage_bps: number; commission: number }
  trades: { count: number; win_avg: number; loss_avg: number; ge20: number; ge50: number; best: number }
  years: { year: number; ret: number; partial: boolean }[]
  months: { month: string; ret: number }[]
  dates: string[]; nav: number[]; drawdown: number[]
  benchmarks: { code: string; name: string; total: number; max_drawdown: number; nav: (number | null)[] | null }[]
}
export type PickSimStats = { strategy: PickStrategy; highlights: PickHighlight[]; kind: 'sim'; sim: PickSim; facts: string[] }
export type PickHighlight = { label: string; value: number; note: string }
export type PickStar = { rank: number; code: string; name: string; value: number | null; tag: string | null }
/** 某一天的战报：讲当天最亮的那件事。首页看板和分享图用。文字和数字都由后端按策略给出。 */
export type PickReport = {
  strategy: PickStrategy; date: string | null; is_today: boolean; today: string; count: number
  /** 趋势类战报：“涨得最好的”算到哪一天（分享图上印这个日期） */
  asof?: string | null
  mode: 'result' | 'list' | 'empty'; title: string; big: { num: string; unit: string; label: string } | null; sub: string
  value_label: string; stars: PickStar[]; note: string; facts: string[]
}
export type PickStrategyCard = PickStrategy & { latest_date: string | null; headline: PickHeadline | null; highlights: PickHighlight[]; latest: PickReport | null }
export type StockPick = { strategy: string; name: string; alias: string; date: string; rank: number; auction_pct: number | null; headline: PickHeadline | null }

export const usePickStrategies = () =>
  useQuery({ queryKey: ['picks'], queryFn: () => get<{ items: PickStrategyCard[] }>('/picks'), staleTime: 60_000 })
export const usePickDay = (strategy: string, date?: string) =>
  useQuery({ queryKey: ['picks', strategy, 'day', date ?? 'latest'], queryFn: () => get<PickDay>(`/picks/${strategy}`, { date }),
             placeholderData: keepPreviousData, staleTime: 10_000,
             // 今天的名单还没出收盘结果：每 15 秒拿一次实时行情
             refetchInterval: q => (q.state.data && q.state.data.is_today && !q.state.data.settled ? 15_000 : false) })
export const usePickReport = (strategy: string, date?: string | null, enabled = true) =>
  useQuery({ queryKey: ['picks', strategy, 'report', date ?? 'latest'], queryFn: () => get<PickReport>(`/picks/${strategy}/report`, { date: date ?? undefined }), enabled, staleTime: 30_000 })
export const usePickStats = (strategy: string) =>
  useQuery({ queryKey: ['picks', strategy, 'stats'], queryFn: () => get<PickStats | PickSimStats>(`/picks/${strategy}/stats`), staleTime: 5 * 60_000 })
export const useStockPick = (code: string) =>
  useQuery({ queryKey: ['picks', 'stock', code], queryFn: () => get<{ pick: StockPick | null }>(`/picks/stock/${code}`), staleTime: 60_000 })

// ---------------------------------------------------------------- 香草报价分析（券商场外期权报价）：登录用户能看，上传和管理要管理员

export type QuoteAnomalyType = 'cheap' | 'rich' | 'jump_up' | 'jump_down' | 'tier' | 'split' | 'near' | 'odd' | 'dropped' | 'new'
export type QuoteAnomaly = {
  code: string; name: string | null; kind: 'stock' | 'etf' | null; type: QuoteAnomalyType; label: string
  value: number | null; text: string; tenor?: number; broker?: string
  /** 报价日收盘到现在最新收盘，这只票涨了多少 */
  since: { from: string; to: string; days: number; ret: number } | null
}
export type QuoteLevel = 'high' | 'watch' | 'obs'
/** 期权费异动：同一家券商和它上一份比，扣掉这家当天的整体调价后，这只票被单独涨了多少。 */
export type QuoteSignal = {
  code: string; name: string | null; kind: 'stock' | 'etf' | null
  /** level 是降档以后的档；raw_level 是降档前的；weak = 本来就是观察、又有要打折扣的原因 */
  level: QuoteLevel; raw_level: QuoteLevel; label: string; weak: boolean; value: number; days: number; text: string
  brokers: { broker: string; rank: number; tenor: number; fee: number; fee_p: number; base: number; ex_abs: number; ex_rel: number; prev_date: string; uniform: boolean }[]
  quota: { broker: string; cap: number; cap_p: number; prev_date: string }[]
  flags: { key: 'vol_state' | 'spot' | 'event' | 'sector' | 'uniform'; text: string }[]
  since: { from: string; to: string; days: number; ret: number } | null
}
export type QuoteMark = { date: string; code: string; user_id: number; username: string; tag: QuoteMarkTag; note: string | null; created_at: string }
export type QuoteMarkTag = '关注' | '能做' | '不碰'
export const QUOTE_MARK_TAGS: QuoteMarkTag[] = ['关注', '能做', '不碰']
export type QuoteBroker = { broker: string; source: 'excel' | 'feishu'; count: number; codes: number; uploaded_at?: string; uploaded_by?: string | null; prev_date: string | null
  /** unchanged：和上一份一模一样（多半没更新）；systemic：当天给很多票都涨了价，不逐只定级；base：个股 1 个月平值整体变了多少 */
  unchanged?: boolean; systemic?: boolean; base?: number | null
  /** quota：这份有没有额度表；quota_prev：上一份有没有（两份都有才比额度） */
  quota?: boolean; quota_prev?: boolean }
export type QuoteParams = {
  sig_obs: [number, number]; sig_watch: [number, number]; sig_high: [number, number]; sig_days: number; sig_sys: number
  rv_state: [number, number]; spot_ret: number; spot_vol: number
  cheap: number; rich: number; jump_rel: number; jump_abs: number; split_ratio: number; split_abs: number; floor_min: number
  level_min: number; segments: number; tier_min: number; near_ratio: number; odd_abs: number; sector_min: number; sector_rate: number; sector_times: number
}
/** 一家券商和别家比：平时贵贱（报价 ÷ 各家中间价的中位数）、几家都报的票里它最便宜的有几只、按档报的票有几只。 */
export type QuoteBrokerCompare = {
  broker: string; codes: number; stocks: number; etfs: number; cheapest: number; compared: number; tiered: number; odd: number
  levels: { tenor: number; level: number; n: number; used: boolean; low: number | null; high: number | null }[]
}
export type QuoteSectorRow = { sector: string; n: number; dropped: number; dropped_rate: number; raised: number; raised_rate: number; cut: number; cut_rate: number; flags: ('dropped' | 'raised' | 'cut')[] }
/** 一家券商和它上一份比，按行业汇总。 */
export type QuoteSectorMoves = {
  broker: string; prev_date: string; floor: { prev: number; now: number } | null
  overall: { n: number; dropped: number; raised: number; cut: number; new: number; dropped_rate: number; raised_rate: number; cut_rate: number }
  sectors: QuoteSectorRow[]
}
export type QuoteUnlock = { code: string; name: string | null; event_date: string; value: number | null; text: string | null; near: number | null; ratio: number | null }
export type QuoteDay = {
  /** 有新数据进来、后台正在重算时为 true：页面先显示上一份，过几秒再取 */
  refreshing?: boolean
  date: string | null; dates: string[]; brokers: QuoteBroker[]; codes?: number; stocks?: number; etfs?: number; floor_rows?: number
  signals: QuoteSignal[]; signal_counts: Record<QuoteLevel, number>; levels: Record<QuoteLevel, string>
  anomalies: QuoteAnomaly[]; counts: Partial<Record<QuoteAnomalyType, number>>; marks: QuoteMark[]
  stats?: {
    since_by_level: { level: QuoteLevel; label: string; n: number; mean: number; up: number }[]
    ratio_hist: { lo: number; n: number }[]; median_ratio: number | null
    level: { date: string; broker: string; m1: number | null; m3: number | null }[]
    since_by_type: { type: QuoteAnomalyType; label: string; n: number; mean: number; up: number }[]
    near_base?: number | null
  }
  rv_asof?: string | null; data_end?: string | null
  /** 判定门槛，用户和管理员都拿得到 */
  params?: QuoteParams; types: Record<QuoteAnomalyType, string>
  compare: QuoteBrokerCompare[]; sectors: QuoteSectorMoves[]; unlocks: QuoteUnlock[]; events_synced: boolean
}
export type QuoteCard = {
  refreshing?: boolean
  date: string | null; brokers: number; codes: number; flagged: number; marked: number; median_ratio?: number | null; sector_alerts?: string[]
  /** flagged = 有期权费异动的票数；signals 是三档各几只 */
  signals: Record<QuoteLevel, number>
  counts: Partial<Record<QuoteAnomalyType, number>>
  stars: { code: string; name: string; label: string; type: QuoteLevel; value: number | null }[]
}
export type QuoteStock = {
  code: string; name: string | null; kind: 'stock' | 'etf' | null; date: string | null
  quotes: { broker: string; strike: number; tenor: number; fee: number; floor: boolean; cap: number | null; quota: number | null }[]
  vols: { tenor: number; rv: number | null; best_fee: number | null; best_broker: string | null; next_fee: number | null; next_broker: string | null; iv: number | null; ratio: number | null }[]
  unlocks?: { event_date: string; value: number | null; text: string | null }[]
  history: { date: string; broker: string; tenor: number; fee: number }[]
  signals: QuoteSignal[]; anomalies: QuoteAnomaly[]; marks: QuoteMark[]
}
export type QuoteJobStatus = {
  feishu: { broker: string; url: string; sheet: string; running?: boolean; ok?: boolean; message?: string; at?: string; date?: string; count?: number; skipped?: boolean }[]
  etf: { running?: boolean; ok?: boolean; message?: string; at?: string; etfs?: number; rows?: number; data_end?: string | null } | null
  events?: { running?: boolean; ok?: boolean; message?: string; at?: string } | null
}
export type QuoteAsk = { date: string; items: { broker: string; date: string; tenor: number; horizon: number; fee: number; floor: boolean }[] }

export const useQuoteCard = (enabled: boolean) =>
  useQuery({ queryKey: ['quotes', 'card'], queryFn: () => get<QuoteCard>('/quotes/card'), enabled, staleTime: 60_000,
             refetchInterval: q => q.state.data?.refreshing ? 4_000 : false })
export const useQuoteDay = (date?: string) =>
  useQuery({ queryKey: ['quotes', 'day', date ?? 'latest'], queryFn: () => get<QuoteDay>('/quotes', { date }), placeholderData: keepPreviousData, staleTime: 30_000,
             refetchInterval: q => q.state.data?.refreshing ? 4_000 : false })
export const useQuoteStock = (code: string, date?: string) =>
  useQuery({ queryKey: ['quotes', 'stock', code, date ?? 'latest'], queryFn: () => get<QuoteStock>(`/quotes/stock/${code}`, { date }), staleTime: 30_000 })
export const useQuoteNotices = (code: string, date: string | null | undefined, enabled: boolean) =>
  useQuery({ queryKey: ['quotes', 'notices', code, date], queryFn: () => get<{ items: { date: string; title: string; url: string }[]; message?: string }>(`/quotes/stock/${code}/notices`, { date: date! }),
             enabled: enabled && !!date, staleTime: 10 * 60_000 })
export const useQuoteJobs = () =>
  useQuery({ queryKey: ['quotes', 'jobs'], queryFn: () => get<QuoteJobStatus>('/quotes/jobs'), refetchInterval: 5_000 })
export const useQuoteAsk = (code: string, enabled: boolean) =>
  useQuery({ queryKey: ['quotes', 'ask', code], queryFn: () => get<{ quotes: QuoteAsk | null }>(`/quotes/ask/${code}`), enabled: enabled && !!code, staleTime: 60_000 })

export const markQuote = (body: { date: string; code: string; tag: QuoteMarkTag; note?: string | null }) => post<{ ok: boolean }>('/quotes/marks', body)
export const unmarkQuote = (date: string, code: string) => post<{ ok: boolean }>('/quotes/marks/remove', { date, code })
export const removeQuoteDay = (date: string, broker: string) => post<{ ok: boolean }>('/quotes/remove', { date, broker })
export const runQuoteJob = (what: 'feishu' | 'etf' | 'events') => post<{ state: string }>(`/quotes/jobs/${what}`, {})
export const renameQuoteBroker = (old: string, name: string) => post<{ ok: boolean; days: number }>('/quotes/rename', { old, new: name })

/** 上传报价表：请求体就是文件本身（不走 multipart）。 */
export async function uploadQuoteFile(file: File, broker: string, date?: string) {
  const q = new URLSearchParams({ broker, filename: file.name, ...(date ? { date } : {}) })
  const res = await fetch(`/api/quotes/upload?${q}`, { method: 'POST', credentials: 'same-origin', body: file,
                                                       headers: { 'Content-Type': 'application/octet-stream' } })
  if (!res.ok) {
    let message = res.statusText
    try { const d = (await res.json()).detail; if (typeof d === 'string') message = d } catch { /* 非 JSON */ }
    throw new ApiError(res.status, message)
  }
  /** quota：读到几只票的额度；quota_only：这份文件只有额度、没有报价；has_quotes：这家这天有没有报价 */
  return res.json() as Promise<{ date: string; broker: string; count: number; codes: number; sheets: string[]; unquoted: number
    quota?: number; quota_sheets?: string[]; quota_only?: boolean; has_quotes?: boolean }>
}
export type QuoteUploadDay = { date: string; broker: string; source: 'excel' | 'feishu'; filename: string | null; count: number; uploaded_at: string; uploaded_by: string | null }
export const useQuoteUploads = () =>
  useQuery({ queryKey: ['quotes', 'uploads'], queryFn: () => get<{ items: QuoteUploadDay[] }>('/quotes/uploads'), staleTime: 30_000 })
