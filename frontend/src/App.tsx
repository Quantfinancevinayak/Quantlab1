import { lazy, Suspense, useEffect, useState } from 'react'
import { Activity, ArrowUpRight, BarChart3, BookOpen, Boxes, ChevronDown, CircleHelp, Clock3, Database, FileChartColumn, FlaskConical, LayoutDashboard, LineChart, LoaderCircle, Plus, RefreshCw, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Trash2, WalletCards, X, Command, ChevronRight } from 'lucide-react'

const EquityChart = lazy(() => import('./EquityChart'))
const MonteCarloChart = lazy(() => import('./MonteCarloChart'))

const API = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
type Page = 'Overview' | 'Strategy Builder' | 'Backtest Results' | 'Walk-Forward' | 'Validation Lab' | 'Compare'
type AnyRecord = Record<string, any>
type ChartPoint = { date: string; value: number; benchmarkValue?: number | null; drawdown?: number | null }
type RuleDraft = { indicator: string; operator: string; threshold: string; parameters: string }

const RULE_OPERATORS = [
  ['crosses_above', 'Crosses above'], ['>', 'Is greater than'], ['>=', 'Is at least'],
  ['crosses_below', 'Crosses below'], ['<', 'Is less than'], ['<=', 'Is at most'],
]
const starterRule = (indicator: string, operator: string, threshold: number): RuleDraft => ({ indicator, operator, threshold: String(threshold), parameters: '{"period":14}' })
const isRelativeStrength = (indicator: string) => indicator === 'RS_20' || indicator === 'RS_55'

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...options,
    headers: { 'Content-Type': 'application/json', ...options?.headers },
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => null)
    throw new Error(detail?.detail ?? `Request failed (${response.status})`)
  }
  if (response.status === 204) return undefined as T
  return response.json() as Promise<T>
}

const navigation: { label: Page; icon: typeof LayoutDashboard; section: string }[] = [
  { label: 'Overview', icon: LayoutDashboard, section: 'WORKSPACE' },
  { label: 'Strategy Builder', icon: SlidersHorizontal, section: 'RESEARCH' },
  { label: 'Backtest Results', icon: LineChart, section: 'RESEARCH' },
  { label: 'Validation Lab', icon: ShieldCheck, section: 'RESEARCH' },
  { label: 'Walk-Forward', icon: RefreshCw, section: 'RESEARCH' },
  { label: 'Compare', icon: BarChart3, section: 'RESEARCH' },
]

function ParameterEditor({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  let parameters: Record<string, string | number> = {}
  try { parameters = JSON.parse(value) as Record<string, string | number> } catch { /* A short inline message below explains invalid input. */ }
  const update = (key: string, next: string | number, numeric: boolean) => onChange(JSON.stringify({
    ...parameters, [key]: numeric ? Number(next) : next,
  }))
  if (!Object.keys(parameters).length) return <div className="parameter-empty">No extra parameters for this indicator.</div>
  return <div className="parameter-grid">{Object.entries(parameters).map(([key, current]) => <label className="parameter-field" key={key}>
    <span>{key.replace(/_/g, ' ')}</span><input className="text-input" type={typeof current === 'number' ? 'number' : 'text'} step={typeof current === 'number' && !Number.isInteger(current) ? '0.1' : '1'} value={current}
      onChange={(event) => update(key, typeof current === 'number' ? event.target.value : event.target.value, typeof current === 'number')} />
  </label>)}</div>
}

function RuleGroupEditor({ title, subtitle, tone, rules, logic, definitions, onRulesChange, onLogicChange }: {
  title: string; subtitle: string; tone: 'entry' | 'exit'; rules: RuleDraft[]; logic: string;
  definitions: AnyRecord[]; onRulesChange: (rules: RuleDraft[]) => void; onLogicChange: (logic: string) => void;
}) {
  const updateRule = (index: number, patch: Partial<RuleDraft>) => onRulesChange(rules.map((rule, i) => i === index ? { ...rule, ...patch } : rule))
  const setIndicator = (index: number, name: string) => {
    const definition = definitions.find((item) => item.name === name)
    updateRule(index, { indicator: name, parameters: JSON.stringify(definition?.default_parameters ?? {}) })
  }
  return <section className={`rule-card ${tone}-rule`}>
    <div className="rule-card-heading"><span className="rule-icon"><ArrowUpRight size={16} /></span><div><strong>{title}</strong><small>{subtitle}</small></div><span className={`rule-badge ${tone === 'exit' ? 'exit-badge' : ''}`}>{tone === 'entry' ? 'BUY' : 'SELL'}</span></div>
    <div className="rule-group-toolbar"><span>Combine conditions</span><div className="logic-toggle" role="group" aria-label={`${title} condition logic`}>
      {(['AND', 'OR']).map((value) => <button type="button" key={value} className={logic === value ? 'selected' : ''} aria-pressed={logic === value} onClick={() => onLogicChange(value)}>{value}</button>)}
    </div></div>
    <div className="rule-conditions">{rules.map((rule, index) => <div className="rule-condition-card" key={`${tone}-${index}`}>
      <div className="condition-title"><span>CONDITION {index + 1}</span>{rules.length > 1 && <button type="button" className="icon-button remove-condition" aria-label={`Remove condition ${index + 1}`} onClick={() => onRulesChange(rules.filter((_, i) => i !== index))}><Trash2 size={14} /></button>}</div>
      <label className="field-label">INDICATOR<select className="text-input" value={rule.indicator} onChange={(event) => setIndicator(index, event.target.value)}>{definitions.length === 0 && <option value="" disabled>Indicators unavailable</option>}{definitions.map((item) => <option value={item.name} key={item.name}>{item.name}</option>)}</select></label>
      <div className="rule-condition-row"><label className="field-label">SIGNAL<select className="text-input" value={rule.operator} onChange={(event) => updateRule(index, { operator: event.target.value })}>{RULE_OPERATORS.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label><label className="field-label">{isRelativeStrength(rule.indicator) ? 'VALUE (%)' : 'VALUE'}<input className="text-input" type="text" inputMode="decimal" value={rule.threshold} onChange={(event) => updateRule(index, { threshold: event.target.value })} placeholder={isRelativeStrength(rule.indicator) ? 'e.g. 5 or -2' : 'Enter a number'} /></label></div>
      <div className="parameter-editor"><div className="parameter-heading">INDICATOR SETTINGS</div><ParameterEditor value={rule.parameters} onChange={(parameters) => updateRule(index, { parameters })} /></div>
      {index < rules.length - 1 && <div className="logic-connector">{logic}</div>}
    </div>)}</div>
    <button type="button" className="add-condition" onClick={() => onRulesChange([...rules, starterRule('RSI', tone === 'entry' ? 'crosses_above' : 'crosses_below', tone === 'entry' ? 50 : 45)])}><Plus size={15} /> Add condition</button>
  </section>
}


export default function App() {
  const [page, setPage] = useState<Page>('Overview')
  const [strategies, setStrategies] = useState<AnyRecord[]>([])
  const [runs, setRuns] = useState<AnyRecord[]>([])
  const [indicatorDefinitions, setIndicatorDefinitions] = useState<AnyRecord[]>([])
  const [entryLogic, setEntryLogic] = useState('AND')
  const [exitLogic, setExitLogic] = useState('AND')
  const [entryRules, setEntryRules] = useState<RuleDraft[]>([starterRule('RSI', 'crosses_above', 50)])
  const [exitRules, setExitRules] = useState<RuleDraft[]>([starterRule('RSI', 'crosses_below', 45)])
  const [activeRun, setActiveRun] = useState<number | null>(null)
  const [equity, setEquity] = useState<AnyRecord[]>([])
  const [metrics, setMetrics] = useState<AnyRecord | null>(null)
  const [activeRunStatus, setActiveRunStatus] = useState<string | null>(null)
  const [activeRunDetail, setActiveRunDetail] = useState<AnyRecord | null>(null)
  const [rebalanceSelections, setRebalanceSelections] = useState<Record<string, string[]>>({})
  const [tradeItems, setTradeItems] = useState<AnyRecord[]>([])
  const [tradeTotal, setTradeTotal] = useState(0)
  const [tradePage, setTradePage] = useState(1)
  const [tradeSide, setTradeSide] = useState('ALL')
  const [tradeSymbol, setTradeSymbol] = useState('')
  const [chartMode, setChartMode] = useState<'equity' | 'drawdown'>('equity')
  const [preflight, setPreflight] = useState<AnyRecord | null>(null)
  const [preflightBusy, setPreflightBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [dataStatus, setDataStatus] = useState<AnyRecord | null>(null)
  const [strategyName, setStrategyName] = useState('RSI momentum — Nifty 500 seed')
  const [universeMode, setUniverseMode] = useState<'seed' | 'custom'>('seed')
  const [customSymbols, setCustomSymbols] = useState('')
  const [runForm, setRunForm] = useState({ start_date: '2010-01-01', end_date: new Date().toISOString().slice(0, 10), initial_capital: 100000, rebalance_frequency: 'quarterly', benchmark_symbol: '^NSEI' })
  const [wfForm, setWfForm] = useState({ ids: '', train_size: 504, test_size: 126, step_size: 126, objective: 'sharpe' })
  const [wfResult, setWfResult] = useState<AnyRecord | null>(null)
  const [validationRuns, setValidationRuns] = useState<AnyRecord[]>([])
  const [validationMethod, setValidationMethod] = useState('timeseries-cv')
  const [validationIds, setValidationIds] = useState('')
  const [validationParameterPath, setValidationParameterPath] = useState('entry.conditions.0.right.value')
  const [validationMetric, setValidationMetric] = useState('sharpe')
  const [validationTrials, setValidationTrials] = useState(1)
  const [validationResult, setValidationResult] = useState<AnyRecord | null>(null)
  const [compareIds, setCompareIds] = useState('')
  const [compareRows, setCompareRows] = useState<AnyRecord[]>([])
  const [searchOpen, setSearchOpen] = useState(false)
  const [searchQuery, setSearchQuery] = useState('')
  const [searchActiveIndex, setSearchActiveIndex] = useState(0)
  const [chartRange, setChartRange] = useState<'1Y' | '3Y' | 'ALL'>('ALL')
  const [cancelBusy, setCancelBusy] = useState(false)
  const [monteCarloResult, setMonteCarloResult] = useState<AnyRecord | null>(null)
  const [monteCarloBusy, setMonteCarloBusy] = useState(false)
  const [monteCarloSettings, setMonteCarloSettings] = useState({ simulations: 5000, horizon_days: 1260, block_length: 20 })

  const refresh = async () => {
    const [strategyData, runData, validationData] = await Promise.allSettled([
      api<AnyRecord[]>('/api/v1/strategies'), api<AnyRecord[]>('/api/v1/backtests'), api<AnyRecord[]>('/api/v1/validation'),
    ])
    if (strategyData.status === 'fulfilled') setStrategies(strategyData.value)
    if (runData.status === 'fulfilled') setRuns(runData.value)
    if (validationData.status === 'fulfilled') setValidationRuns(validationData.value)
    try {
      const definitions = await api<AnyRecord[]>('/api/v1/indicators')
      setIndicatorDefinitions(definitions)
      if (definitions.length === 0) setNotice('The backend returned no supported indicators. Refresh after checking the API connection.')
    } catch {
      setIndicatorDefinitions([])
      setNotice('Could not load indicators from the backend. Check the API connection, then select Refresh.')
    }
    try { setDataStatus(await api<AnyRecord>('/api/v1/data/status')) } catch { /* Status is also available through API readiness. */ }
  }

  useEffect(() => { void refresh() }, [])
  useEffect(() => { setPreflight(null) }, [universeMode, customSymbols, runForm.start_date, runForm.end_date, runForm.benchmark_symbol])
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === 'k') { event.preventDefault(); setSearchOpen(true) }
      if (event.key === 'Escape') setSearchOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [])
  useEffect(() => {
    if (activeRun === null) return
    let cancelled = false
    const poll = async () => {
      try {
        while (!cancelled) {
          const detail = await api<AnyRecord>(`/api/v1/backtests/${activeRun}`)
          if (cancelled) return
          setActiveRunStatus(detail.status)
          setActiveRunDetail(detail)
          if (detail.status === 'completed') {
            const [curve, metric, selectionPage] = await Promise.all([
              api<AnyRecord>(`/api/v1/backtests/${activeRun}/equity-curve`),
              api<AnyRecord>(`/api/v1/backtests/${activeRun}/metrics`),
              api<AnyRecord>(`/api/v1/backtests/${activeRun}/selections?limit=100`),
            ])
            if (!cancelled) { setEquity(curve.items ?? []); setMetrics(metric); setRebalanceSelections(Object.fromEntries(selectionPage.items ?? [])); await refresh() }
            return
          }
          if (detail.status === 'cancelled') {
            if (!cancelled) setNotice(`Backtest #${activeRun} was cancelled.`)
            return
          }
          if (detail.status === 'failed') {
            if (!cancelled) setNotice(`Backtest #${activeRun} failed: ${detail.error_message ?? 'Unknown error'}`)
            return
          }
          await new Promise((resolve) => window.setTimeout(resolve, 2000))
        }
      } catch (error) {
        if (!cancelled) setNotice((error as Error).message)
      }
    }
    setEquity([]); setMetrics(null); setMonteCarloResult(null); setActiveRunStatus('queued'); setActiveRunDetail(null)
    setRebalanceSelections({}); setTradeItems([]); setTradeTotal(0); setTradePage(1)
    void poll()
    return () => { cancelled = true }
  }, [activeRun])

  useEffect(() => {
    if (activeRun === null || activeRunStatus !== 'completed') return
    const params = new URLSearchParams({ page: String(tradePage), page_size: '25' })
    if (tradeSide !== 'ALL') params.set('side', tradeSide)
    if (tradeSymbol.trim()) params.set('symbol', tradeSymbol.trim())
    let cancelled = false
    void api<AnyRecord>(`/api/v1/backtests/${activeRun}/trades?${params}`).then((result) => {
      if (!cancelled) { setTradeItems(result.items ?? []); setTradeTotal(result.total ?? 0) }
    }).catch((error) => { if (!cancelled) setNotice((error as Error).message) })
    return () => { cancelled = true }
  }, [activeRun, activeRunStatus, tradePage, tradeSide, tradeSymbol])

  const latestMetric = activeRun ? metrics : null
  let previousBenchmarkValue: number | null = null
  const chartData: ChartPoint[] = equity.map((row) => {
    let benchmarkValue = row.benchmark_value as number | null
    if (benchmarkValue != null && previousBenchmarkValue != null) {
      const move = benchmarkValue / previousBenchmarkValue
      if (move < 0.7 || move > 1.3) benchmarkValue = null
    }
    if (benchmarkValue != null) previousBenchmarkValue = benchmarkValue
    return {
      date: row.date.slice(0, 10),
      value: row.portfolio_value,
      benchmarkValue,
      drawdown: row.drawdown,
    }
  })
  const rangeStart = chartData.length ? new Date(chartData[chartData.length - 1].date) : new Date()
  if (chartRange === '1Y') rangeStart.setFullYear(rangeStart.getFullYear() - 1)
  if (chartRange === '3Y') rangeStart.setFullYear(rangeStart.getFullYear() - 3)
  const visibleChartData = chartRange === 'ALL' ? chartData : chartData.filter((point) => new Date(point.date) >= rangeStart)
  const searchItems = [
    ...navigation.map((item) => ({ label: item.label, detail: 'Navigate to page', action: () => { setPage(item.label); setSearchOpen(false) } })),
    ...runs.slice(0, 10).map((run) => ({ label: `Backtest #${run.id}`, detail: `${run.start_date} → ${run.end_date} · ${run.status}`, action: () => { void loadRun(run.id); setSearchOpen(false) } })),
  ].filter((item) => `${item.label} ${item.detail}`.toLowerCase().includes(searchQuery.toLowerCase()))
  useEffect(() => {
    if (!searchOpen) return
    const onSearchKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'ArrowDown') { event.preventDefault(); setSearchActiveIndex((index) => Math.max(0, Math.min(index + 1, searchItems.length - 1))) }
      if (event.key === 'ArrowUp') { event.preventDefault(); setSearchActiveIndex((index) => Math.max(index - 1, 0)) }
      if (event.key === 'Enter' && searchItems[searchActiveIndex]) { event.preventDefault(); searchItems[searchActiveIndex].action() }
    }
    window.addEventListener('keydown', onSearchKeyDown)
    return () => window.removeEventListener('keydown', onSearchKeyDown)
  }, [searchOpen, searchItems, searchActiveIndex])
  const groupedNavigation = ['WORKSPACE', 'RESEARCH']

  const selectedUniverse = () => {
    const symbols = [...new Set(customSymbols.split(',').map((symbol) => symbol.trim().toUpperCase()).filter(Boolean))]
    if (universeMode === 'custom') {
      if (!symbols.length) throw new Error('Add at least one ticker for the custom universe.')
      return { name: 'CUSTOM_TICKERS', version: 'user-custom-v1', mode: 'custom', symbols, survivorship_biased: false, completeness: 'unknown' }
    }
    return { name: 'NIFTY500_USER_SEED', version: 'user-seed-498-v1', mode: 'current_constituents', symbols: [], survivorship_biased: true, completeness: 'incomplete_user_seed' }
  }

  const requestPreflight = async () => {
    const result = await api<AnyRecord>('/api/v1/backtests/preflight', {
      method: 'POST',
      body: JSON.stringify({
        universe: selectedUniverse(),
        start_date: runForm.start_date,
        end_date: runForm.end_date,
        rebalance_frequency: runForm.rebalance_frequency,
        benchmark_symbol: runForm.benchmark_symbol.trim() || null,
      }),
    })
    setPreflight(result)
    return result
  }

  const checkCoverage = async () => {
    setPreflightBusy(true)
    try { await requestPreflight() }
    catch (error) { setNotice((error as Error).message) }
    finally { setPreflightBusy(false) }
  }

  const cancelActiveRun = async () => {
    if (activeRun === null) return
    setCancelBusy(true)
    try {
      const result = await api<AnyRecord>(`/api/v1/backtests/${activeRun}/cancel`, { method: 'POST' })
      setNotice(result.status === 'cancelled' ? `Backtest #${activeRun} cancelled.` : `Cancellation requested for backtest #${activeRun}.`)
    } catch (error) { setNotice((error as Error).message) }
    finally { setCancelBusy(false) }
  }

  const saveAndRun = async () => {
    setBusy(true); setNotice('')
    try {
      const ruleDrafts = [...entryRules, ...exitRules]
      if (ruleDrafts.some((rule) => !rule.threshold.trim() || !Number.isFinite(Number(rule.threshold)))) {
        throw new Error('Enter a valid numeric value for every entry and exit rule.')
      }
      const dataStatus = await api<AnyRecord>('/api/v1/data/status')
      if (!dataStatus.price_row_count) {
        throw new Error('The shared market-data database has no stored prices yet. Ask the workspace operator to load the research dataset.')
      }
      const universe = selectedUniverse()
      const readiness = await requestPreflight()
      if (!readiness.symbols_with_prices || !readiness.price_rows) {
        throw new Error('No prices are stored for this universe and date range. Adjust the tickers or dates before running.')
      }
      const saved = await api<AnyRecord>('/api/v1/strategies', { method: 'POST', body: JSON.stringify({
        schema_version: '1.0', name: strategyName,
        description: `${entryRules.length} entry condition(s) combined with ${entryLogic}; ${exitRules.length} exit condition(s) combined with ${exitLogic}. Select and rerank the top 20 passing stocks on every rebalance using the displayed factor weights.`,
        universe,
        entry: { logic: entryLogic, conditions: entryRules.map((rule) => ({
          left: { type: 'indicator', name: rule.indicator, parameters: JSON.parse(rule.parameters) },
          operator: rule.operator, right: { type: 'constant', value: Number(rule.threshold) / (isRelativeStrength(rule.indicator) ? 100 : 1) },
        })) },
        exit: { logic: exitLogic, conditions: exitRules.map((rule) => ({
          left: { type: 'indicator', name: rule.indicator, parameters: JSON.parse(rule.parameters) },
          operator: rule.operator, right: { type: 'constant', value: Number(rule.threshold) / (isRelativeStrength(rule.indicator) ? 100 : 1) },
        })) },
      }) })
      setStrategies((items) => [saved, ...items])
      const result = await api<AnyRecord>('/api/v1/backtests/run', { method: 'POST', body: JSON.stringify({ strategy_id: saved.id, ...runForm, benchmark_symbol: runForm.benchmark_symbol.trim() || null }) })
      setActiveRun(result.backtest_run_id); setPage('Backtest Results')
      setNotice(`Backtest #${result.backtest_run_id} queued. ${readiness.symbols_with_prices}/${readiness.requested_symbols} stocks have prices; expected runtime ${formatDuration(readiness.runtime_estimate_seconds)}. Results will appear here when the worker finishes.`)
      await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const loadRun = async (runId: number) => { setActiveRun(runId); setPage('Backtest Results') }
  const runMonteCarlo = async () => {
    if (activeRun === null) return
    setMonteCarloBusy(true); setNotice('')
    try {
      const result = await api<AnyRecord>(`/api/v1/backtests/${activeRun}/monte-carlo`, {
        method: 'POST', body: JSON.stringify(monteCarloSettings),
      })
      setMonteCarloResult(result)
    } catch (error) { setNotice((error as Error).message) }
    finally { setMonteCarloBusy(false) }
  }
  const runWalkForward = async () => {
    setBusy(true); setNotice('')
    try {
      const ids = [...new Set(wfForm.ids.split(',').map((value) => value.trim()).filter(Boolean).map(Number).filter(Number.isInteger))]
      if (ids.length < 2) throw new Error('Walk-forward needs at least two completed backtest runs. Select two runs below or enter their IDs.')
      const unavailable = ids.filter((id) => !runs.some((run) => run.id === id && run.status === 'completed'))
      if (unavailable.length) throw new Error(`These run IDs are missing or not complete: ${unavailable.map((id) => `#${id}`).join(', ')}.`)
      const result = await api<AnyRecord>('/api/v1/validation/walk-forward', { method: 'POST', body: JSON.stringify({ backtest_run_ids: ids, train_size: Number(wfForm.train_size), test_size: Number(wfForm.test_size), step_size: Number(wfForm.step_size), objective: wfForm.objective, expanding: true, gap: 0, max_folds: 10 }) })
      setWfResult(result); await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const toggleWalkForwardRun = (id: number) => {
    const selected = new Set(wfForm.ids.split(',').map((value) => value.trim()).filter(Boolean).map(Number).filter(Number.isInteger))
    if (selected.has(id)) selected.delete(id); else selected.add(id)
    setWfForm({ ...wfForm, ids: [...selected].join(', ') })
  }
  const runValidation = async () => {
    setBusy(true); setNotice('')
    try {
      const ids = [...new Set(validationIds.split(',').map((value) => value.trim()).filter(Boolean).map(Number).filter(Number.isInteger))]
      const multiple = ['cpcv', 'pbo', 'parameter-sensitivity'].includes(validationMethod)
      if (multiple ? ids.length < 2 : ids.length !== 1) {
        throw new Error(multiple
          ? 'This validation method needs at least two completed backtest IDs.'
          : 'This validation method needs exactly one completed backtest ID.')
      }
      let endpoint = `/api/v1/validation/${validationMethod}`
      let body: AnyRecord
      if (validationMethod === 'timeseries-cv') body = { backtest_run_id: ids[0], n_splits: 5 }
      else if (validationMethod === 'purged-cv') body = { backtest_run_id: ids[0], n_splits: 5, label_horizon: 1, embargo: 1 }
      else if (validationMethod === 'cpcv') body = { backtest_run_ids: ids, n_groups: 6, n_test_groups: 2, label_horizon: 1, embargo: 1 }
      else if (validationMethod === 'pbo') body = { backtest_run_ids: ids, n_blocks: 8 }
      else if (validationMethod === 'dsr') body = { backtest_run_id: ids[0], number_of_trials: Number(validationTrials) }
      else body = { backtest_run_ids: ids, parameter_path: validationParameterPath, metric: validationMetric }
      const result = await api<AnyRecord>(endpoint, { method: 'POST', body: JSON.stringify(body) })
      setValidationResult(result); await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const loadValidation = async (runId: number) => {
    try { setValidationResult(await api<AnyRecord>(`/api/v1/validation/${runId}`)) }
    catch (error) { setNotice((error as Error).message) }
  }
  const runComparison = async () => {
    setBusy(true)
    try {
      const ids = compareIds.split(',').map(Number).filter(Number.isFinite)
      const items = await Promise.all(ids.map(async (id) => {
        const [run, metrics] = await Promise.all([
          api<AnyRecord>(`/api/v1/backtests/${id}`),
          api<AnyRecord>(`/api/v1/backtests/${id}/metrics`),
        ])
        return { id, ...run, metrics }
      }))
      setCompareRows(items)
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }

  const strategyQualityWarnings = [
    (new Date(runForm.end_date).getTime() - new Date(runForm.start_date).getTime()) / 86_400_000 < 365 * 3
      ? 'The selected period is shorter than three years; results may miss important market regimes.' : '',
    universeMode === 'seed' ? 'The Nifty seed uses current membership and can introduce survivorship bias.' : '',
    !runForm.benchmark_symbol.trim() ? 'No benchmark is selected; relative-strength ranking will be neutral.' : '',
  ].filter(Boolean)

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark"><Activity size={19} /></div><span>quant<span className="brand-light">lab</span></span><span className="brand-version">RESEARCH</span></div>
      <div className="workspace-select"><div className="workspace-avatar">V</div><div className="workspace-copy"><strong>Personal workspace</strong><span>Local research</span></div><ChevronDown size={15} /></div>
      <nav>{groupedNavigation.map((section) => <div className="nav-section" key={section}><div className="nav-label">{section}</div>{navigation.filter((item) => item.section === section).map(({ label, icon: Icon }) => <button className={`nav-item ${page === label ? 'active' : ''}`} key={label} onClick={() => setPage(label)}><Icon size={17} /><span>{label}</span>{label === 'Validation Lab' && validationRuns.length > 0 && <small>{validationRuns.length}</small>}</button>)}</div>)}</nav>
      <div className="sidebar-bottom"><div className="storage-card"><div className="storage-head"><Database size={15} /><span>SHARED MARKET DATA</span></div><strong>{Number(dataStatus?.price_row_count ?? 0).toLocaleString()} <em>daily bars</em></strong><p>{Number(dataStatus?.security_count ?? 0).toLocaleString()} securities · stored centrally</p></div><button className="nav-item"><Settings2 size={17} /><span>Settings</span></button><div className="profile"><div className="profile-avatar">VC</div><div><strong>Vinayak C.</strong><span>Quant researcher</span></div><CircleHelp size={17} /></div></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="breadcrumb">Workspace <span>/</span> <strong>{page}</strong></div><div className="top-actions"><div className="market-status"><span className="status-dot" /> POSTGRESQL <b>WORKER</b></div><button className="search-trigger" aria-label="Search workspace" onClick={() => { setSearchQuery(''); setSearchOpen(true) }}><Search size={15} /><span>Search</span><kbd>⌘ K</kbd></button><button className="avatar-small" aria-label="Vinayak profile">VC</button></div></header>
      <div className="content-wrap">
        <div className="page-heading"><div><div className="eyebrow"><Sparkles size={13} /> QUANT RESEARCH WORKSPACE</div><h1>{page === 'Overview' ? 'Good research starts here.' : page}</h1><p>{page === 'Overview' ? 'Build, test, and validate systematic strategies on Indian equity data.' : page === 'Strategy Builder' ? 'Choose any supported daily indicator and configure its parameters for entry and exit.' : page === 'Walk-Forward' ? 'Select candidates in sample. Measure only what happens after the cutoff.' : 'Review saved experiments and research diagnostics.'}</p></div><div className="heading-actions"><span className="date-chip"><Clock3 size={14} /> {new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })}</span><button className="button secondary" onClick={() => void refresh()}><RefreshCw size={15} /> Refresh</button></div></div>
        {notice && <div className="notice"><span>{notice}</span><button onClick={() => setNotice('')}>×</button></div>}
        {page === 'Overview' && <>
          <div className="welcome-panel"><div className="welcome-glow" /><div className="welcome-copy"><div className="eyebrow light"><span className="live-pill">RESEARCH READY</span> YOUR WORKSPACE</div><h2>Turn a hypothesis into<br /><span>a measured strategy.</span></h2><p>Build and validate indicator based strategies using stored historical prices.</p><button className="button primary" onClick={() => setPage('Strategy Builder')}>Build a strategy <ArrowUpRight size={16} /></button></div><div className="welcome-art"><div className="art-orbit orbit-one" /><div className="art-orbit orbit-two" /><div className="art-core"><Activity size={32} /></div><div className="art-tag tag-a">NO LOOK-AHEAD</div><div className="art-tag tag-b">DAILY OHLCV</div><div className="art-line line-a" /><div className="art-line line-b" /></div></div>
          <div className="metric-grid"><MetricCard label="Saved strategies" value={strategies.length} change="THIS SESSION" icon={FlaskConical} tone="violet" /><MetricCard label="Backtest runs" value={runs.length} change="THIS SESSION" icon={FileChartColumn} tone="blue" /><MetricCard label="Supported indicators" value={indicatorDefinitions.length} change="AVAILABLE" icon={ShieldCheck} tone="green" /><MetricCard label="Universe symbols" value={498} change="SUPPLIED SEED" icon={Boxes} tone="amber" /></div>
          <div className="dashboard-grid"><section className="panel performance-panel"><PanelHeading title="Latest portfolio curve" subtitle={activeRun ? `Backtest #${activeRun}` : 'Select a completed run to inspect its equity curve'} action={activeRun ? 'VIEW RESULTS' : undefined} onAction={() => setPage('Backtest Results')} /><div className="chart-legend"><span><i className="legend-dot cyan" /> Portfolio value</span><div className="chart-tools">{(['1Y', '3Y', 'ALL'] as const).map((range) => <button className={`range-button ${chartRange === range ? 'selected' : ''}`} key={range} onClick={() => setChartRange(range)}>{range}</button>)}<span className="chart-range">{activeRun ? `${visibleChartData[0]?.date ?? ''} — ${visibleChartData[visibleChartData.length - 1]?.date ?? ''}` : 'No run selected'}</span></div></div>{activeRun && chartData.length ? <Suspense fallback={<div className="chart-area" />}><EquityChart data={visibleChartData} /></Suspense> : <EmptyChart onClick={() => setPage('Strategy Builder')} />}</section><section className="panel activity-panel"><PanelHeading title="Recent backtests" subtitle="Your latest research runs" action="VIEW ALL" onAction={() => setPage('Backtest Results')} />{runs.slice(0, 5).map((run) => <button className="run-row" key={run.id} onClick={() => void loadRun(run.id)}><div className="run-icon"><LineChart size={16} /></div><div className="run-info"><strong>Backtest #{run.id}</strong><span>{run.start_date} → {run.end_date}</span></div><span className={`run-status ${run.status}`}>{run.status}</span><ArrowUpRight size={15} className="row-arrow" /></button>)}{runs.length === 0 && <EmptyRows text="No completed backtests yet." />}</section></div>
          <div className="bottom-grid"><section className="panel"><PanelHeading title="Saved strategies" subtitle="Saved in PostgreSQL" action="OPEN BUILDER" onAction={() => setPage('Strategy Builder')} />{strategies.slice(0, 4).map((strategy) => <div className="strategy-row" key={strategy.id}><span className="strategy-mark"><Activity size={15} /></span><div><strong>{strategy.name}</strong><span>{new Date(strategy.updated_at).toLocaleDateString()}</span></div><span className="tiny-tag">STRATEGY</span></div>)}{strategies.length === 0 && <EmptyRows text="Save a strategy to see it here." />}</section><section className="panel note-panel"><div className="note-icon"><ShieldCheck size={18} /></div><div><div className="note-title">Stored market data</div><p>Backtests use stored prices and run in a worker. The strategy applies your selected indicators at each rebalance date.</p></div></section></div>
        </>}
        {page === 'Strategy Builder' && <div className="builder-layout"><section className="panel builder-main">
          <div className="section-top"><div><div className="eyebrow">STRATEGY WORKSPACE · 01</div><h2>Define your trading rules</h2><p className="fixed-period-note">Build entry and exit signals with supported indicators and clear, editable parameters.</p></div><span className="schema-tag"><Database size={13} /> STORED DATA</span></div>
          <label className="field-label strategy-name-field">STRATEGY NAME<input className="text-input" value={strategyName} onChange={(e) => setStrategyName(e.target.value)} placeholder="e.g. RSI trend confirmation" /></label>
          <div className="callout"><Boxes size={16} /><span>Backtests use prices stored in the shared database. Market data is managed by the workspace operator.</span></div>
          <div className="rule-editor-grid">
            <RuleGroupEditor title="Entry signal" subtitle="Conditions that open a position" tone="entry" rules={entryRules} logic={entryLogic} definitions={indicatorDefinitions} onRulesChange={setEntryRules} onLogicChange={setEntryLogic} />
            <RuleGroupEditor title="Exit signal" subtitle="Conditions that close a position" tone="exit" rules={exitRules} logic={exitLogic} definitions={indicatorDefinitions} onRulesChange={setExitRules} onLogicChange={setExitLogic} />
          </div>
          <section className="ranking-rule-card">
            <div className="ranking-rule-heading"><div><div className="eyebrow">PORTFOLIO RANKING</div><h3>Top 20 passing stocks</h3></div><span className="ranking-cycle">RERANKS EACH REBALANCE</span></div>
            <p>Entry and exit rules filter candidates first. The backtest then selects the highest-scoring 20, using only values available on that rebalance date.</p>
            <div className="ranking-weight-grid"><span><strong>25%</strong> RSI z-score</span><span><strong>25%</strong> Lower volatility</span><span><strong>25%</strong> ADX</span><span><strong>12.5%</strong> RS_20</span><span><strong>12.5%</strong> RS_55</span></div>
            <small>Factor values are percentile-ranked across passing candidates. RSI z-score uses a 20-session window; relative strength compares stock returns with the selected benchmark.</small>
          </section>
          <div className="form-divider" /><div className="section-top"><div><div className="eyebrow">PORTFOLIO & PERIOD · 02</div><h2>Set the simulation</h2></div><WalletCards size={19} className="muted-icon" /></div>
          <div className="field-grid"><label className="field-label">UNIVERSE<select className="text-input" value={universeMode} onChange={(e) => setUniverseMode(e.target.value as 'seed' | 'custom')}><option value="seed">Nifty 500 supplied seed</option><option value="custom">Choose specific tickers</option></select><small>Current seed includes 498 stocks and has incomplete stored coverage.</small></label><label className="field-label">REBALANCE<select className="text-input" value={runForm.rebalance_frequency} onChange={(e) => setRunForm({ ...runForm, rebalance_frequency: e.target.value })}><option value="quarterly">Quarterly</option><option value="semiannual">Semiannual</option></select></label><label className="field-label">START DATE<input className="text-input" type="date" value={runForm.start_date} onChange={(e) => setRunForm({ ...runForm, start_date: e.target.value })} /></label><label className="field-label">END DATE<input className="text-input" type="date" value={runForm.end_date} onChange={(e) => setRunForm({ ...runForm, end_date: e.target.value })} /></label><label className="field-label">STARTING CAPITAL (₹)<input className="text-input" type="number" min="1" value={runForm.initial_capital} onChange={(e) => setRunForm({ ...runForm, initial_capital: Number(e.target.value) })} /></label><label className="field-label">BENCHMARK SYMBOL<input className="text-input" value={runForm.benchmark_symbol} onChange={(e) => setRunForm({ ...runForm, benchmark_symbol: e.target.value })} /></label></div>
          {universeMode === 'custom' && <label className="field-label ticker-input-field">TICKERS<input className="text-input" value={customSymbols} onChange={(e) => setCustomSymbols(e.target.value)} placeholder="e.g. RELIANCE.NS, TCS.NS, INFY.NS" /><small>Comma-separated Yahoo Finance symbols. Only stored price data is used; missing tickers are listed for the operator.</small></label>}
          <div className="builder-footer"><span><ShieldCheck size={15} /> {Number(dataStatus?.security_count ?? 0).toLocaleString()} securities · {Number(dataStatus?.price_row_count ?? 0).toLocaleString()} stored bars</span><button className="button primary" onClick={() => void saveAndRun()} disabled={busy || !dataStatus?.price_row_count}>{busy ? <LoaderCircle className="spin" size={16} /> : <Activity size={16} />} Run backtest</button></div>
        </section><aside className="builder-aside"><section className="panel readiness-panel"><PanelHeading title="Data readiness" subtitle="Check coverage before running" /><button className="button secondary readiness-button" onClick={() => void checkCoverage()} disabled={preflightBusy}>{preflightBusy ? <LoaderCircle className="spin" size={15} /> : <Database size={15} />} Check coverage & runtime</button>{preflight && <><div className="readiness-stats"><div><strong>{preflight.coverage_percent}%</strong><span>stocks with prices</span></div><div><strong>{preflight.symbols_with_prices}/{preflight.requested_symbols}</strong><span>available tickers</span></div><div><strong>{formatDuration(preflight.runtime_estimate_seconds)}</strong><span>estimated runtime</span></div></div><p className="readiness-date">{preflight.price_rows.toLocaleString()} daily bars · {preflight.first_available_date ?? 'No start'} to {preflight.last_available_date ?? 'No end'}</p>{preflight.warnings.map((warning: string) => <div className="quality-warning" key={warning}><ShieldCheck size={14} />{warning}</div>)}{preflight.missing_symbols?.length > 0 && <details className="missing-symbols"><summary>See missing tickers ({preflight.missing_symbols.length}{preflight.missing_symbols_truncated ? '+' : ''})</summary><span>{preflight.missing_symbols.join(', ')}</span></details>}</>}</section><section className="panel"><PanelHeading title="Signal preview" subtitle="Your current rule logic" /><div className="signal-preview"><div><span>BUY WHEN · {entryLogic}</span><strong>{entryRules.map((rule) => `${rule.indicator} ${rule.operator.replace(/_/g, ' ')} ${rule.threshold}${isRelativeStrength(rule.indicator) ? '%' : ''}`).join(` ${entryLogic} `)}</strong></div><div><span>SELL WHEN · {exitLogic}</span><strong>{exitRules.map((rule) => `${rule.indicator} ${rule.operator.replace(/_/g, ' ')} ${rule.threshold}${isRelativeStrength(rule.indicator) ? '%' : ''}`).join(` ${exitLogic} `)}</strong></div></div><div className="indicator-row"><span className="indicator-dot" /><div><strong>Daily bars · {runForm.rebalance_frequency}</strong><span>Signals are evaluated at each scheduled rebalance.</span></div></div>{strategyQualityWarnings.map((warning) => <div className="quality-warning" key={warning}><ShieldCheck size={14} />{warning}</div>)}</section><div className="method-card"><ShieldCheck size={18} /><strong>Research assumptions</strong><p>Orders execute on the next available session. Results and settings are saved with your run.</p></div></aside></div>}
        {page === 'Backtest Results' && <ResultsPage runs={runs} activeRun={activeRun} status={activeRunStatus} detail={activeRunDetail} rebalanceSelections={rebalanceSelections} onSelect={(id) => void loadRun(id)} onCancel={() => void cancelActiveRun()} cancelBusy={cancelBusy} chartData={chartData} chartMode={chartMode} onChartMode={setChartMode} metrics={latestMetric} equity={equity} trades={tradeItems} tradeTotal={tradeTotal} tradePage={tradePage} setTradePage={setTradePage} tradeSide={tradeSide} setTradeSide={setTradeSide} tradeSymbol={tradeSymbol} setTradeSymbol={(value) => { setTradeSymbol(value); setTradePage(1) }} monteCarlo={monteCarloResult} monteCarloBusy={monteCarloBusy} monteCarloSettings={monteCarloSettings} setMonteCarloSettings={setMonteCarloSettings} onRunMonteCarlo={() => void runMonteCarlo()} />}
        {page === 'Walk-Forward' && <div className="research-layout"><section className="panel form-panel"><PanelHeading title="Walk-forward replay" subtitle="Select among candidate strategies using earlier data, then test the winner on later dates." />
          <label className="field-label">CANDIDATE BACKTEST IDS<input className="text-input" placeholder="Select at least two completed runs below" value={wfForm.ids} onChange={(e) => setWfForm({ ...wfForm, ids: e.target.value })} /><small>Use at least two completed runs with matching portfolio and transaction-cost settings. Change strategy rules between candidates.</small></label>
          <div className="candidate-picker">{runs.filter((run) => run.status === 'completed').map((run) => { const chosen = wfForm.ids.split(',').map((value) => value.trim()).filter(Boolean).map(Number).includes(run.id); return <button type="button" key={run.id} className={`candidate-chip ${chosen ? 'selected' : ''}`} aria-pressed={chosen} onClick={() => toggleWalkForwardRun(run.id)}><span>#{run.id}</span>{run.start_date} → {run.end_date}</button> })}{runs.every((run) => run.status !== 'completed') && <span className="candidate-empty">Complete at least two backtests before running walk-forward.</span>}</div>
          <div className="field-grid"><NumberField label="TRAINING DAYS" value={wfForm.train_size} min={20} onChange={(n) => setWfForm({ ...wfForm, train_size: n })} /><NumberField label="TEST DAYS" value={wfForm.test_size} onChange={(n) => setWfForm({ ...wfForm, test_size: n })} /><NumberField label="STEP DAYS" value={wfForm.step_size} onChange={(n) => setWfForm({ ...wfForm, step_size: n })} /><label className="field-label">SELECTION OBJECTIVE<select className="text-input" value={wfForm.objective} onChange={(e) => setWfForm({ ...wfForm, objective: e.target.value })}><option value="sharpe">Sharpe ratio</option><option value="total_return">Total return</option></select></label></div>
          <div className="callout"><ShieldCheck size={16} /><span>Training and test windows use common daily observations. The winner is selected from training only; each test fold starts fresh and liquidates at its last close. Increase or reduce window sizes to fit the overlap between your runs.</span></div><button className="button primary" onClick={() => void runWalkForward()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Run walk-forward</button></section><section className="panel"><PanelHeading title="Walk-forward result" subtitle={wfResult ? `Validation #${wfResult.id}` : 'Fold-by-fold out-of-sample performance'} />{wfResult ? <WfReport result={wfResult} /> : <EmptyRows text="Choose at least two completed candidates to generate chronological test folds." />}</section></div>}
        {page === 'Validation Lab' && <div className="research-layout"><section className="panel form-panel"><PanelHeading title="Validation lab" subtitle="Check time-series robustness, multiple testing, and parameter stability." />
          <label className="field-label">METHOD<select className="text-input" value={validationMethod} onChange={(e) => setValidationMethod(e.target.value)}><option value="timeseries-cv">Time series split</option><option value="purged-cv">Purged K-Fold</option><option value="cpcv">Combinatorial purged CV</option><option value="pbo">Probability of backtest overfitting</option><option value="dsr">Deflated Sharpe ratio</option><option value="parameter-sensitivity">Parameter sensitivity</option></select></label>
          <label className="field-label">BACKTEST IDS<input className="text-input" placeholder={['cpcv', 'pbo', 'parameter-sensitivity'].includes(validationMethod) ? 'e.g. 12, 14' : 'e.g. 12'} value={validationIds} onChange={(e) => setValidationIds(e.target.value)} /><small>{['cpcv', 'pbo', 'parameter-sensitivity'].includes(validationMethod) ? 'At least two completed candidate runs with matching dates.' : 'One completed backtest run.'}</small></label>
          {validationMethod === 'dsr' && <NumberField label="NUMBER OF STRATEGY TRIALS" value={validationTrials} onChange={setValidationTrials} />}
          {validationMethod === 'parameter-sensitivity' && <><label className="field-label">PARAMETER PATH<input className="text-input" value={validationParameterPath} onChange={(e) => setValidationParameterPath(e.target.value)} placeholder="entry.conditions.0.right.value" /><small>Dot path into the saved strategy, for example entry.conditions.0.right.value.</small></label><label className="field-label">METRIC<select className="text-input" value={validationMetric} onChange={(e) => setValidationMetric(e.target.value)}><option value="sharpe">Sharpe ratio</option><option value="cagr">CAGR</option><option value="sortino">Sortino ratio</option><option value="maximum_drawdown">Maximum drawdown</option><option value="calmar">Calmar ratio</option><option value="total_return">Total return</option></select></label></>}
          <div className="callout"><BookOpen size={16} /><span>These diagnostics use saved daily backtest returns. Candidate methods need overlapping dates; walk-forward is available separately and requires two candidates plus enough observations for each fold.</span></div><button className="button primary" onClick={() => void runValidation()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <ShieldCheck size={16} />} Run analysis</button></section>
          <section className="panel validation-output-panel"><PanelHeading title="Analysis output" subtitle={validationResult ? `${validationLabel(validationResult.validation_method)} · Run #${validationResult.id}` : 'Readable fold metrics and robustness summaries'} />{validationResult ? <ValidationReport result={validationResult} /> : <EmptyRows text="Choose a method and run an analysis to see its results here." />}</section>
          <section className="panel recent-validation"><PanelHeading title="Recent validation runs" subtitle="Saved analyses" />{validationRuns.slice(0, 6).map((row) => <button className="validation-row validation-row-button" key={row.id} onClick={() => void loadValidation(row.id)}><span className="run-icon"><ShieldCheck size={15} /></span><div><strong>#{row.id} · {validationLabel(row.validation_method)}</strong><span>{new Date(row.created_at).toLocaleString()}</span></div><ChevronRight size={15} /></button>)}</section></div>}
        {page === 'Compare' && <section className="panel compare-panel"><PanelHeading title="Strategy comparison" subtitle="Compare performance, data coverage, and runtime side by side." /><div className="compare-controls"><input className="text-input" placeholder="Backtest IDs, e.g. 4, 7, 9" value={compareIds} onChange={(e) => setCompareIds(e.target.value)} /><button className="button primary" onClick={() => void runComparison()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={15} /> : <BarChart3 size={15} />} Compare runs</button></div>{compareRows.length > 0 ? <div className="table-scroll"><table><thead><tr><th>RUN</th><th>STRATEGY</th><th>PERIOD</th><th>CAGR</th><th>SHARPE</th><th>SORTINO</th><th>MAX DD</th><th>TURNOVER</th><th>DATA</th><th>RUNTIME</th></tr></thead><tbody>{compareRows.map((row) => <tr key={row.id}><td className="mono">#{row.id}</td><td>Strategy #{row.strategy_id}</td><td>{row.start_date} — {row.end_date}</td><td>{fmtPct(row.metrics?.cagr)}</td><td>{fmtNum(row.metrics?.sharpe)}</td><td>{fmtNum(row.metrics?.sortino)}</td><td className="negative">{fmtPct(row.metrics?.maximum_drawdown)}</td><td>{fmtNum(row.metrics?.turnover)}</td><td>{row.execution_metadata?.dataset_snapshot ? `${row.execution_metadata.dataset_snapshot.symbols_with_prices}/${row.execution_metadata.dataset_snapshot.universe_symbol_count}` : '—'}</td><td>{row.runtime_seconds == null ? '—' : formatDuration(row.runtime_seconds)}</td></tr>)}</tbody></table></div> : <EmptyRows text="Enter completed backtest IDs to compare their saved performance metrics." />}</section>}
        <footer className="footer"><span>QUANTLAB RESEARCH PLATFORM</span><span>Local mode <i className="status-dot" /> · Historical data quality matters</span></footer>
      </div>
    </main>
    {searchOpen && <div className="command-backdrop" onMouseDown={(event) => { if (event.target === event.currentTarget) setSearchOpen(false) }}><section className="command-dialog" role="dialog" aria-modal="true" aria-label="Search workspace"><div className="command-search"><Search size={18} /><input autoFocus placeholder="Search pages and backtests..." value={searchQuery} onChange={(event) => { setSearchQuery(event.target.value); setSearchActiveIndex(0) }} /><kbd>ESC</kbd><button aria-label="Close search" onClick={() => setSearchOpen(false)}><X size={17} /></button></div><div className="command-label">{searchQuery ? 'SEARCH RESULTS' : 'QUICK NAVIGATION'}</div><div className="command-results">{searchItems.length ? searchItems.map((item, index) => <button className={`command-item ${searchActiveIndex === index ? 'selected' : ''}`} key={item.label} onMouseEnter={() => setSearchActiveIndex(index)} onClick={item.action}><span className="command-item-icon"><Command size={15} /></span><span><strong>{item.label}</strong><small>{item.detail}</small></span><ChevronRight size={15} /></button>) : <p className="command-empty">No pages or backtests match “{searchQuery}”.</p>}</div><div className="command-hint">↑ ↓ TO NAVIGATE <span>↵ TO OPEN</span></div></section></div>}
  </div>
}

function MetricCard({ label, value, change, icon: Icon, tone }: { label: string; value: string | number; change: string; icon: typeof Activity; tone: string }) {
  return <div className="metric-card"><div className={`metric-icon ${tone}`}><Icon size={17} /></div><div className="metric-label">{label}</div><div className="metric-value">{typeof value === 'number' ? value.toLocaleString() : value}</div><div className="metric-foot"><span className="metric-change">{change}</span><span className="metric-caption">CURRENT WORKSPACE</span></div></div>
}
function PanelHeading({ title, subtitle, action, onAction }: { title: string; subtitle?: string; action?: string; onAction?: () => void }) {
  return <div className="panel-heading"><div><h3>{title}</h3>{subtitle && <p>{subtitle}</p>}</div>{action && <button className="text-action" onClick={onAction}>{action} <ArrowUpRight size={13} /></button>}</div>
}
function EmptyRows({ text }: { text: string }) { return <div className="empty-rows"><span className="empty-symbol"><Activity size={18} /></span><p>{text}</p></div> }
function EmptyChart({ onClick }: { onClick: () => void }) { return <div className="empty-chart"><div className="empty-chart-icon"><LineChart size={21} /></div><strong>Your equity curve will appear here</strong><span>Choose a saved backtest or create a new strategy run.</span><button className="text-action" onClick={onClick}>CREATE FIRST BACKTEST <ArrowUpRight size={13} /></button></div> }
function formatDuration(seconds: number) {
  if (!Number.isFinite(seconds) || seconds < 0) return '—'
  if (seconds < 60) return `${Math.round(seconds)} sec`
  const minutes = Math.floor(seconds / 60)
  const remaining = Math.round(seconds % 60)
  return remaining ? `${minutes} min ${remaining} sec` : `${minutes} min`
}
function ChartView({ data, mode }: { data: ChartPoint[]; mode: 'equity' | 'drawdown' }) {
  return <Suspense fallback={<div className="chart-area" />}><EquityChart data={data} mode={mode} /></Suspense>
}
function ResultsPage({ runs, activeRun, status, detail, rebalanceSelections, onSelect, onCancel, cancelBusy, chartData, chartMode, onChartMode, metrics, equity, trades, tradeTotal, tradePage, setTradePage, tradeSide, setTradeSide, tradeSymbol, setTradeSymbol, monteCarlo, monteCarloBusy, monteCarloSettings, setMonteCarloSettings, onRunMonteCarlo }: {
  runs: AnyRecord[]; activeRun: number | null; status: string | null; detail: AnyRecord | null;
  rebalanceSelections: Record<string, string[]>; onSelect: (id: number) => void; onCancel: () => void; cancelBusy: boolean;
  chartData: ChartPoint[]; chartMode: 'equity' | 'drawdown'; onChartMode: (mode: 'equity' | 'drawdown') => void;
  metrics: AnyRecord | null; equity: AnyRecord[]; trades: AnyRecord[]; tradeTotal: number; tradePage: number;
  setTradePage: (page: number) => void; tradeSide: string; setTradeSide: (side: string) => void;
  tradeSymbol: string; setTradeSymbol: (symbol: string) => void;
  monteCarlo: AnyRecord | null; monteCarloBusy: boolean;
  monteCarloSettings: { simulations: number; horizon_days: number; block_length: number };
  setMonteCarloSettings: (settings: { simulations: number; horizon_days: number; block_length: number }) => void;
  onRunMonteCarlo: () => void;
}) {
  const running = status === 'running' || status === 'queued'
  const selections = Object.entries(rebalanceSelections).sort(([a], [b]) => a.localeCompare(b))
  const metadata = detail?.execution_metadata ?? {}
  const dataset = metadata.dataset_snapshot ?? {}
  const estimateRange: number[] | undefined = metadata.preflight_snapshot?.runtime_estimate_range_seconds
  const totalTradePages = Math.max(1, Math.ceil(tradeTotal / 25))
  return <>
    <section className="panel results-toolbar">
      <div><div className="eyebrow">BACKTEST OUTPUT</div><h2>{activeRun ? `Backtest #${activeRun}` : 'Choose a backtest run'}</h2>
        {activeRun && <p className={`result-state ${status ?? 'queued'}`}><span className="status-dot" />{status ?? 'Loading run status'}{detail?.phase ? ` · ${detail.phase}` : ''}</p>}
      </div>
      <select className="text-input run-picker" value={activeRun ?? ''} onChange={(e) => onSelect(Number(e.target.value))}>
        <option value="" disabled>Select a run</option>{runs.map((run) => <option value={run.id} key={run.id}>#{run.id} · {run.start_date} to {run.end_date} · {run.status}</option>)}
      </select>
      {running && <button className="button danger-button" onClick={onCancel} disabled={cancelBusy}>{cancelBusy ? <LoaderCircle className="spin" size={15} /> : <X size={15} />}{detail?.cancel_requested ? 'Cancelling…' : 'Cancel run'}</button>}
    </section>
    {running && <section className="panel progress-panel"><div className="progress-copy"><strong>{detail?.phase ?? 'Waiting for worker'}</strong><span>{detail?.runtime_seconds != null ? `${formatDuration(detail.runtime_seconds)} elapsed` : 'Waiting in queue'}{detail?.queue_wait_seconds ? ` · ${formatDuration(detail.queue_wait_seconds)} queue wait` : ''}</span></div><div className="progress-track"><span style={{ width: `${Math.max(2, detail?.progress ?? 0)}%` }} /></div><div className="progress-caption"><span>Progress{estimateRange?.length === 2 ? ` · estimate ${formatDuration(estimateRange[0])}–${formatDuration(estimateRange[1])}` : ''}</span><strong>{detail?.progress ?? 0}%</strong></div></section>}
    {metrics && <div className="metric-grid results-metrics"><MetricValue label="TOTAL RETURN" value={fmtPct(metrics.total_return)} tone="positive" /><MetricValue label="CAGR" value={fmtPct(metrics.cagr)} /><MetricValue label="SHARPE RATIO" value={fmtNum(metrics.sharpe)} /><MetricValue label="SORTINO RATIO" value={fmtNum(metrics.sortino)} /><MetricValue label="MAX DRAWDOWN" value={fmtPct(metrics.maximum_drawdown)} tone="negative" /><MetricValue label="TURNOVER" value={fmtNum(metrics.turnover)} /></div>}
    <section className="panel result-chart-panel">
      <div className="chart-panel-heading"><PanelHeading title={chartMode === 'equity' ? 'Portfolio vs benchmark' : 'Portfolio drawdown'} subtitle={equity.length ? `${equity.length.toLocaleString()} daily observations · fees and slippage included` : 'Daily performance view'} /><div className="chart-mode-toggle"><button className={chartMode === 'equity' ? 'selected' : ''} onClick={() => onChartMode('equity')}>Equity</button><button className={chartMode === 'drawdown' ? 'selected' : ''} onClick={() => onChartMode('drawdown')}>Drawdown</button></div></div>
      {chartData.length ? <ChartView data={chartData} mode={chartMode} /> : <div className="result-empty"><div className={running ? 'loader-orbit' : 'result-empty-icon'}>{running ? <LoaderCircle size={23} /> : <LineChart size={22} />}</div><strong>{status === 'failed' ? 'No result was saved' : running ? 'Backtest in progress' : 'Your next insight starts here'}</strong><span>{status === 'failed' ? detail?.error_message ?? 'Review the strategy and date range, then retry.' : status === 'cancelled' ? 'This run stopped before saving results.' : 'Choose a run to inspect its performance.'}</span></div>}
      {chartMode === 'equity' && equity.length > 0 && <div className="chart-legend"><span><i className="legend-dot cyan" /> Portfolio</span>{equity.some((row) => row.benchmark_value != null) && <span><i className="legend-dot benchmark" /> Benchmark</span>}</div>}
    </section>
    {status === 'completed' && <section className="panel monte-carlo-panel">
      <div className="monte-carlo-heading"><PanelHeading title="Portfolio Monte Carlo" subtitle="Forward return paths sampled from this backtest’s realized daily returns" />
        <button className="button primary" onClick={onRunMonteCarlo} disabled={monteCarloBusy}>{monteCarloBusy ? <LoaderCircle className="spin" size={15} /> : <Activity size={15} />}{monteCarloBusy ? 'Simulating…' : monteCarlo ? 'Rerun simulation' : 'Run simulation'}</button>
      </div>
      <div className="monte-carlo-controls">
        <NumberField label="SIMULATIONS" min={100} value={monteCarloSettings.simulations} onChange={(simulations) => setMonteCarloSettings({ ...monteCarloSettings, simulations: Math.min(5000, simulations) })} />
        <NumberField label="HORIZON · TRADING DAYS" min={20} value={monteCarloSettings.horizon_days} onChange={(horizon_days) => setMonteCarloSettings({ ...monteCarloSettings, horizon_days: Math.min(2520, horizon_days) })} />
        <NumberField label="BLOCK · TRADING DAYS" min={2} value={monteCarloSettings.block_length} onChange={(block_length) => setMonteCarloSettings({ ...monteCarloSettings, block_length: Math.min(252, block_length) })} />
      </div>
      {monteCarlo ? <>
        <div className="mc-legend"><span className="p5">P5</span><span className="p25">P25</span><span className="p50">Median</span><span className="p75">P75</span><span className="p95">P95</span><small>{monteCarlo.simulations.toLocaleString()} paths · {monteCarlo.horizon_days.toLocaleString()} trading days</small></div>
        <Suspense fallback={<div className="chart-area" />}><MonteCarloChart data={monteCarlo.fan} /></Suspense>
        <div className="mc-summary-grid">
          <div><span>5TH PERCENTILE END VALUE</span><strong>₹{Number(monteCarlo.terminal_value_percentiles.p5).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</strong></div>
          <div><span>MEDIAN END VALUE</span><strong>₹{Number(monteCarlo.terminal_value_percentiles.p50).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</strong></div>
          <div><span>95TH PERCENTILE END VALUE</span><strong>₹{Number(monteCarlo.terminal_value_percentiles.p95).toLocaleString('en-IN', { maximumFractionDigits: 0 })}</strong></div>
          <div><span>PROBABILITY OF LOSS</span><strong>{fmtPct(monteCarlo.probability_of_loss)}</strong></div>
          <div><span>5TH PERCENTILE MAX DRAWDOWN</span><strong className="negative">{fmtPct(monteCarlo.maximum_drawdown_percentiles.p5)}</strong></div>
        </div>
        <p className="mc-assumption"><ShieldCheck size={15} /> Circular block bootstrap of realized daily portfolio returns. Blocks preserve short return sequences; the backtest’s transaction costs remain embedded in returns and are not re-estimated. This is a scenario analysis based on historical behavior, not a forecast.</p>
      </> : <div className="mc-empty"><Activity size={20} /><span>Run a simulation to see portfolio value ranges and drawdown risk.</span></div>}
    </section>}
    {selections.length > 0 && <section className="panel rebalance-selection-panel"><PanelHeading title="Stocks selected at rebalance" subtitle="Screened candidates and final top-ranked picks" />{selections.map(([day, symbols]) => <div className="rebalance-selection-row" key={day}><strong>{day}</strong><span>{symbols.length ? symbols.join(', ') : 'No stocks qualified; portfolio stayed in cash.'}</span></div>)}</section>}
    {status === 'completed' && <section className="panel trades-panel"><div className="trades-heading"><PanelHeading title="Trade ledger" subtitle={`${tradeTotal.toLocaleString()} saved orders · filter by side or ticker`} /><div className="trade-filters"><select className="text-input" value={tradeSide} onChange={(event) => { setTradeSide(event.target.value); setTradePage(1) }}><option value="ALL">All sides</option><option value="BUY">Buys</option><option value="SELL">Sells</option></select><input className="text-input" value={tradeSymbol} onChange={(event) => setTradeSymbol(event.target.value)} placeholder="Filter ticker" /></div></div><div className="table-scroll"><table><thead><tr><th>DATE</th><th>TICKER</th><th>SIDE</th><th>REASON</th><th>QUANTITY</th><th>PRICE</th><th>COSTS</th><th>REALIZED P&L</th></tr></thead><tbody>{trades.map((trade, index) => <tr key={`${trade.date}-${trade.symbol}-${index}`}><td>{trade.date}</td><td className="mono">{trade.symbol}</td><td className={trade.side === 'BUY' ? 'positive' : 'negative'}>{trade.side}</td><td>{trade.reason.replace(/_/g, ' ')}</td><td>{trade.quantity.toLocaleString('en-IN', { maximumFractionDigits: 3 })}</td><td>₹{trade.reference_price.toLocaleString('en-IN', { maximumFractionDigits: 2 })}</td><td>₹{trade.total_costs.toLocaleString('en-IN', { maximumFractionDigits: 2 })}</td><td>{trade.realized_pnl == null ? '—' : `₹${trade.realized_pnl.toLocaleString('en-IN', { maximumFractionDigits: 2 })}`}</td></tr>)}</tbody></table>{trades.length === 0 && <EmptyRows text="No trades match these filters." />}</div><div className="trade-pagination"><span>Page {tradePage} of {totalTradePages}</span><div><button className="button secondary" disabled={tradePage <= 1} onClick={() => setTradePage(tradePage - 1)}>Previous</button><button className="button secondary" disabled={tradePage >= totalTradePages} onClick={() => setTradePage(tradePage + 1)}>Next</button></div></div></section>}
    <div className="bottom-grid"><section className="panel"><PanelHeading title="Run provenance" subtitle="Saved with this result for reproducibility" />{activeRun && <><div className="details-grid"><span>Run ID</span><strong>#{activeRun}</strong><span>Runtime</span><strong>{detail?.runtime_seconds != null ? formatDuration(detail.runtime_seconds) : '—'}</strong><span>Queue wait</span><strong>{detail?.queue_wait_seconds != null ? formatDuration(detail.queue_wait_seconds) : '—'}</strong><span>Trading days</span><strong>{equity.length.toLocaleString()}</strong><span>Total trades</span><strong>{metrics?.total_trades ?? '—'}</strong><span>Universe version</span><strong>{metadata.universe_version ?? '—'}</strong><span>Strategy fingerprint</span><strong title={metadata.strategy_fingerprint}>{metadata.strategy_fingerprint?.slice(0, 16) ?? '—'}</strong><span>Price dataset</span><strong>{dataset.symbols_with_prices != null ? `${dataset.symbols_with_prices}/${dataset.universe_symbol_count} tickers · ${dataset.price_rows_loaded?.toLocaleString()} bars` : '—'}</strong><span>Data date range</span><strong>{dataset.first_price_date ?? '—'} → {dataset.last_price_date ?? '—'}</strong><span>Engine version</span><strong>{metadata.engine_version ?? '—'}</strong></div><details className="provenance-details"><summary>Saved execution settings</summary><pre>{JSON.stringify(detail?.execution_settings ?? {}, null, 2)}</pre></details><details className="provenance-details"><summary>Saved strategy snapshot</summary><pre>{JSON.stringify(metadata.strategy_snapshot ?? {}, null, 2)}</pre></details></>}</section><section className="method-card"><ShieldCheck size={18} /><strong>Execution assumptions</strong><p>Stored PostgreSQL prices, next-session order fills, saved strategy snapshot, and ranking weights are attached to this run.</p></section></div>
  </>
}
function MetricValue({ label, value, tone }: { label: string; value: string; tone?: string }) { return <div className="metric-card compact"><div className="metric-label">{label}</div><div className={`metric-value ${tone ?? ''}`}>{value}</div><div className="metric-caption">SAVED BACKTEST</div></div> }
function NumberField({ label, value, min = 1, onChange }: { label: string; value: number; min?: number; onChange: (value: number) => void }) { return <label className="field-label">{label}<input className="text-input" type="number" min={min} value={value} onChange={(e) => onChange(Number(e.target.value))} /></label> }
function WfReport({ result }: { result: AnyRecord }) {
  const report = result.results
  const combined = report?.combined_oos?.metrics
  return <><div className="wf-summary"><div><span>COMBINED OOS RETURN</span><strong>{fmtPct(combined?.total_return)}</strong></div><div><span>OOS SHARPE</span><strong>{fmtNum(combined?.sharpe)}</strong></div><div><span>MAX DRAWDOWN</span><strong className="negative">{fmtPct(combined?.max_drawdown)}</strong></div></div><div className="fold-list">{report?.folds?.map((fold: AnyRecord) => <div className="fold-card" key={fold.fold}><div className="fold-number">{String(fold.fold).padStart(2, '0')}</div><div className="fold-dates"><strong>{fold.test_start} → {fold.test_end}</strong><span>Train through {fold.training_end} · candidate #{fold.selected_candidate_run_id}</span></div><div className="fold-sharpe"><span>OOS SHARPE</span><strong>{fmtNum(fold.oos_metrics?.sharpe)}</strong></div></div>)}</div><p className="interpretation">{report?.interpretation}</p></>
}
function validationLabel(method: string) {
  const labels: Record<string, string> = {
    timeseries_cv: 'Time series split', purged_cv: 'Purged K-Fold', cpcv: 'Combinatorial purged CV',
    pbo: 'Probability of backtest overfitting', dsr: 'Deflated Sharpe ratio',
    parameter_sensitivity: 'Parameter sensitivity', walk_forward: 'Walk-forward replay',
  }
  return labels[method] ?? method.replace(/[_-]/g, ' ')
}
function ValidationReport({ result }: { result: AnyRecord }) {
  const report = result.results ?? {}
  const metricCards: [string, string][] = []
  if (typeof report.dsr === 'number') metricCards.push(['DSR probability', fmtPct(report.dsr)])
  if (typeof report.pbo === 'number') metricCards.push(['Overfitting probability', fmtPct(report.pbo)])
  if (typeof report.annualized_sharpe === 'number') metricCards.push(['Annualized Sharpe', fmtNum(report.annualized_sharpe)])
  if (typeof report.strategy_trials === 'number') metricCards.push(['Strategy trials', String(report.strategy_trials)])
  if (typeof report.trials === 'number') metricCards.push(['Trials considered', String(report.trials)])
  if (typeof report.observations === 'number') metricCards.push(['Daily observations', report.observations.toLocaleString()])
  if (typeof report.split_count === 'number') metricCards.push(['Purged test splits', String(report.split_count)])
  if (Array.isArray(report.oos_paths)) metricCards.push(['Reconstructed OOS paths', String(report.oos_paths.length)])
  if (Array.isArray(report.folds)) metricCards.push(['Chronological folds', String(report.folds.length)])
  if (Array.isArray(report.points)) metricCards.push(['Parameter variants', String(report.points.length)])
  const folds = Array.isArray(report.folds) ? report.folds : []
  const splits = Array.isArray(report.splits) ? report.splits : []
  const paths = Array.isArray(report.oos_paths) ? report.oos_paths : []
  const points = Array.isArray(report.points) ? report.points : []
  const partitions = Array.isArray(report.partitions) ? report.partitions : []
  return <div className="validation-report">
    {metricCards.length > 0 && <div className="validation-summary-grid">{metricCards.map(([label, value]) => <div className="validation-summary-card" key={label}><span>{label}</span><strong>{value}</strong></div>)}</div>}
    {(result.validation_method === 'timeseries_cv' || result.validation_method === 'purged_cv') && folds.length > 0 && <RobustnessFingerprint folds={folds} />}
    {report.interpretation && <div className="validation-interpretation"><ShieldCheck size={16} /><p>{report.interpretation}</p></div>}
    {folds.length > 0 && <div className="validation-table-wrap"><h4>Fold results</h4><div className="table-scroll"><table><thead><tr><th>FOLD</th><th>TEST WINDOW</th><th>TRAIN DAYS</th><th>TEST DAYS</th><th>TEST RETURN</th><th>TEST SHARPE</th><th>MAX DRAWDOWN</th></tr></thead><tbody>{folds.map((fold: AnyRecord, index: number) => { const test = fold.test_metrics ?? fold.oos_metrics ?? {}; const trainCount = fold.train_observations_after_purge ?? fold.train_metrics?.observations ?? '—'; return <tr key={fold.fold ?? index}><td>{fold.fold ?? index + 1}</td><td>{fold.test_start ?? '—'}{fold.test_end ? ` → ${fold.test_end}` : ''}</td><td>{trainCount}</td><td>{fold.test_observations ?? test.observations ?? '—'}</td><td>{fmtPct(test.total_return)}</td><td>{fmtNum(test.sharpe)}</td><td>{fmtPct(test.max_drawdown)}</td></tr> })}</tbody></table></div></div>}
    {splits.length > 0 && <div className="validation-table-wrap"><h4>Purged split results</h4><div className="table-scroll"><table><thead><tr><th>SPLIT</th><th>TEST GROUPS</th><th>TRAIN DAYS AFTER PURGE</th><th>OOS RETURN</th><th>OOS SHARPE</th><th>MAX DRAWDOWN</th></tr></thead><tbody>{splits.map((split: AnyRecord, index: number) => <tr key={index}><td>{index + 1}</td><td>{(split.test_groups ?? []).map((group: number) => group + 1).join(', ') || '—'}</td><td>{split.train_observations_after_purge ?? '—'}</td><td>{fmtPct(split.oos_metrics?.total_return)}</td><td>{fmtNum(split.oos_metrics?.sharpe)}</td><td>{fmtPct(split.oos_metrics?.max_drawdown)}</td></tr>)}</tbody></table></div></div>}
    {paths.length > 0 && <div className="validation-table-wrap"><h4>Reconstructed out-of-sample paths</h4><div className="table-scroll"><table><thead><tr><th>PATH</th><th>OOS RETURN</th><th>SHARPE</th><th>VOLATILITY</th><th>MAX DRAWDOWN</th></tr></thead><tbody>{paths.map((path: AnyRecord) => <tr key={path.path}><td>{path.path}</td><td>{fmtPct(path.metrics?.total_return)}</td><td>{fmtNum(path.metrics?.sharpe)}</td><td>{fmtPct(path.metrics?.volatility)}</td><td>{fmtPct(path.metrics?.max_drawdown)}</td></tr>)}</tbody></table></div></div>}
    {points.length > 0 && <div className="validation-table-wrap"><h4>Parameter comparison</h4><p className="validation-caption">{report.parameter_path} · {report.metric?.replace(/_/g, ' ')}</p><div className="table-scroll"><table><thead><tr><th>BACKTEST</th><th>STRATEGY</th><th>PARAMETER VALUE</th><th>{report.metric?.replace(/_/g, ' ').toUpperCase()}</th></tr></thead><tbody>{points.map((point: AnyRecord) => <tr key={point.backtest_run_id}><td>#{point.backtest_run_id}</td><td>#{point.strategy_id}</td><td>{String(point.parameter_value)}</td><td>{report.metric?.includes('drawdown') || report.metric === 'total_return' ? fmtPct(point.metric) : fmtNum(point.metric)}</td></tr>)}</tbody></table></div></div>}
    {partitions.length > 0 && <div className="validation-table-wrap"><h4>In-sample winners on held-out blocks</h4><div className="table-scroll"><table><thead><tr><th>PARTITION</th><th>IN-SAMPLE BLOCKS</th><th>HELD-OUT BLOCKS</th><th>SELECTED STRATEGY</th><th>OOS RANK PERCENTILE</th></tr></thead><tbody>{partitions.slice(0, 12).map((part: AnyRecord, index: number) => <tr key={index}><td>{index + 1}</td><td>{(part.in_sample_blocks ?? []).map((n: number) => n + 1).join(', ')}</td><td>{(part.out_of_sample_blocks ?? []).map((n: number) => n + 1).join(', ')}</td><td>{part.in_sample_winner}</td><td>{fmtPct(part.selected_oos_percentile)}</td></tr>)}</tbody></table></div>{partitions.length > 12 && <p className="validation-caption">Showing 12 of {partitions.length} partitions.</p>}</div>}
    {report.method_note && <p className="validation-method-note">{report.method_note}</p>}
    {metricCards.length === 0 && !folds.length && !splits.length && !points.length && !partitions.length && <EmptyRows text="This analysis returned no reportable metrics." />}
  </div>
}
function RobustnessFingerprint({ folds }: { folds: AnyRecord[] }) {
  const observations = folds.map((fold, index) => ({ label: String(fold.fold ?? index + 1), train: fold.train_metrics?.sharpe, test: (fold.test_metrics ?? fold.oos_metrics)?.sharpe, return: (fold.test_metrics ?? fold.oos_metrics)?.total_return })).filter((fold) => typeof fold.test === 'number')
  if (!observations.length) return null
  const sorted = observations.map((fold) => fold.test as number).sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  const median = sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2
  const positive = observations.filter((fold) => (fold.test as number) > 0).length
  const rate = positive / observations.length
  const returns = observations.map((fold) => fold.return).filter((value): value is number => typeof value === 'number').sort((a, b) => a - b)
  const returnMiddle = Math.floor(returns.length / 2)
  const medianReturn = returns.length ? returns.length % 2 ? returns[returnMiddle] : (returns[returnMiddle - 1] + returns[returnMiddle]) / 2 : null
  const trainFolds = observations.filter((fold) => typeof fold.train === 'number')
  const meanTrain = trainFolds.length ? trainFolds.reduce((sum, fold) => sum + (fold.train as number), 0) / trainFolds.length : null
  const meanTest = observations.reduce((sum, fold) => sum + (fold.test as number), 0) / observations.length
  const checks = [
    { label: 'Consistency', detail: `${positive}/${observations.length} folds have positive test Sharpe`, pass: rate >= .7 },
    { label: 'Out-of-sample return', detail: medianReturn == null ? 'Return data unavailable' : `Median held-out return ${fmtPct(medianReturn)}`, pass: medianReturn != null && medianReturn > 0 },
    { label: 'Train-to-test hold', detail: meanTrain == null ? 'Training Sharpe unavailable' : `Mean Sharpe ${meanTrain.toFixed(2)} → ${meanTest.toFixed(2)}`, pass: meanTrain != null && meanTrain > 0 && meanTest >= meanTrain * .5 },
  ]
  const passed = checks.filter((check) => check.pass).length
  const title = observations.length < 3 ? 'Early read' : passed === 3 ? 'Robust across tested folds' : passed === 2 ? 'Promising, with a weak spot' : 'Robustness not established'
  const tone = observations.length < 3 ? 'limited' : passed === 3 ? 'strong' : passed === 2 ? 'mixed' : 'weak'
  const maxAbs = Math.max(...observations.map((fold) => Math.abs(fold.test as number)), .25)
  return <section className={`robustness-fingerprint ${tone}`} aria-label="Cross-validation robustness fingerprint"><div className="fingerprint-heading"><div><span className="fingerprint-kicker">OUT-OF-SAMPLE EVIDENCE</span><h4>Robustness fingerprint</h4><p>Each tile is one held-out fold. Color shows whether its Sharpe was positive; height shows its magnitude.</p></div><strong className="fingerprint-verdict">{title}</strong></div><div className="fingerprint-checks">{checks.map((check) => <div className={check.pass ? 'check-pass' : 'check-review'} key={check.label}><span>{check.pass ? '✓' : '•'}</span><div><strong>{check.label}</strong><small>{check.detail}</small></div><b>{check.pass ? 'PASS' : 'REVIEW'}</b></div>)}</div><div className="fingerprint-metrics"><div><span>MEDIAN TEST SHARPE</span><strong>{median.toFixed(2)}</strong></div><div><span>MEDIAN TEST RETURN</span><strong>{medianReturn == null ? '—' : fmtPct(medianReturn)}</strong></div><div><span>CHECKS PASSED</span><strong>{passed}/3</strong></div></div><div className="fingerprint-strip" role="img" aria-label={`${positive} of ${observations.length} folds had positive out-of-sample Sharpe`}>{observations.map((fold) => <div className={`fingerprint-fold ${(fold.test as number) > 0 ? 'positive' : 'negative'}`} key={fold.label} title={`Fold ${fold.label}: OOS Sharpe ${(fold.test as number).toFixed(2)}${typeof fold.return === 'number' ? ` · Return ${(fold.return * 100).toFixed(1)}%` : ''}`}><span>{fold.label}</span><i style={{ height: `${Math.max(10, Math.abs(fold.test as number) / maxAbs * 100)}%` }} /></div>)}</div><p className="fingerprint-caveat">“Robust” requires at least three folds and all checks: 70% positive test Sharpe, positive median held-out return, and mean test Sharpe retaining at least half of a positive mean training Sharpe. This heuristic is not a guarantee of future returns.</p></section>
}
function fmtPct(value: unknown) { return typeof value === 'number' ? `${(value * 100).toFixed(2)}%` : '—' }
function fmtNum(value: unknown) { return typeof value === 'number' ? value.toFixed(2) : '—' }
