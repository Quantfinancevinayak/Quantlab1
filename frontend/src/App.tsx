import { lazy, Suspense, useEffect, useMemo, useState } from 'react'
import { Activity, ArrowUpRight, BarChart3, BookOpen, Boxes, ChevronDown, CircleHelp, Clock3, Database, FileChartColumn, FlaskConical, LayoutDashboard, LineChart, LoaderCircle, Plus, RefreshCw, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, Trash2, WalletCards } from 'lucide-react'

const EquityChart = lazy(() => import('./EquityChart'))

const API = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
type Page = 'Overview' | 'Strategy Builder' | 'Backtest Results' | 'Walk-Forward' | 'Validation Lab' | 'Compare'
type AnyRecord = Record<string, any>
type Rule = { indicator: string; period: number; operator: string; value: number }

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
  { label: 'Walk-Forward', icon: RefreshCw, section: 'RESEARCH' },
  { label: 'Validation Lab', icon: ShieldCheck, section: 'RESEARCH' },
  { label: 'Compare', icon: BarChart3, section: 'RESEARCH' },
]

const initialRule = (): Rule => ({ indicator: 'RSI', period: 14, operator: '>', value: 50 })

export default function App() {
  const [page, setPage] = useState<Page>('Overview')
  const [strategies, setStrategies] = useState<AnyRecord[]>([])
  const [runs, setRuns] = useState<AnyRecord[]>([])
  const [indicators, setIndicators] = useState<AnyRecord[]>([])
  const [status, setStatus] = useState<AnyRecord | null>(null)
  const [activeRun, setActiveRun] = useState<number | null>(null)
  const [equity, setEquity] = useState<AnyRecord[]>([])
  const [metrics, setMetrics] = useState<AnyRecord | null>(null)
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [strategyName, setStrategyName] = useState('RSI momentum — Nifty 500')
  const [entryRules, setEntryRules] = useState<Rule[]>([initialRule()])
  const [exitRules, setExitRules] = useState<Rule[]>([{ indicator: 'RSI', period: 14, operator: '<', value: 45 }])
  const [entryLogic, setEntryLogic] = useState<'AND' | 'OR'>('AND')
  const [exitLogic, setExitLogic] = useState<'AND' | 'OR'>('AND')
  const [runForm, setRunForm] = useState({ start_date: '2010-01-01', end_date: new Date().toISOString().slice(0, 10), initial_capital: 100000, rebalance_frequency: 'quarterly' })
  const [wfForm, setWfForm] = useState({ ids: '', train_size: 504, test_size: 126, step_size: 126, objective: 'sharpe' })
  const [wfResult, setWfResult] = useState<AnyRecord | null>(null)
  const [validationRuns, setValidationRuns] = useState<AnyRecord[]>([])
  const [validationMethod, setValidationMethod] = useState('pbo')
  const [validationIds, setValidationIds] = useState('')
  const [validationResult, setValidationResult] = useState<AnyRecord | null>(null)
  const [compareIds, setCompareIds] = useState('')
  const [compareRows, setCompareRows] = useState<AnyRecord[]>([])

  const refresh = async () => {
    const [strategyData, runData, indicatorData, statusData, validationData] = await Promise.allSettled([
      api<AnyRecord[]>('/api/v1/strategies'), api<AnyRecord[]>('/api/v1/backtests'),
      api<AnyRecord[]>('/api/v1/indicators'), api<AnyRecord>('/api/v1/data/status'),
      api<AnyRecord[]>('/api/v1/validation'),
    ])
    if (strategyData.status === 'fulfilled') setStrategies(strategyData.value)
    if (runData.status === 'fulfilled') setRuns(runData.value)
    if (indicatorData.status === 'fulfilled') setIndicators(indicatorData.value)
    if (statusData.status === 'fulfilled') setStatus(statusData.value)
    if (validationData.status === 'fulfilled') setValidationRuns(validationData.value)
  }

  useEffect(() => { void refresh() }, [])
  useEffect(() => {
    if (activeRun === null) return
    void Promise.all([
      api<AnyRecord[]>(`/api/v1/backtests/${activeRun}/equity-curve`).then(setEquity),
      api<AnyRecord>(`/api/v1/backtests/${activeRun}/metrics`).then(setMetrics),
    ]).catch((error: Error) => setNotice(error.message))
  }, [activeRun])

  const usableIndicators = useMemo(() => indicators.map((item) => item.name as string), [indicators])
  const latestMetric = activeRun ? metrics : null
  const chartData: { date: string; value: number }[] = equity.map((row) => ({ date: row.date.slice(0, 10), value: row.portfolio_value }))
  const groupedNavigation = ['WORKSPACE', 'RESEARCH']

  const addRule = (type: 'entry' | 'exit') => {
    const setter = type === 'entry' ? setEntryRules : setExitRules
    setter((rows) => [...rows, initialRule()])
  }
  const updateRule = (type: 'entry' | 'exit', index: number, key: keyof Rule, value: string | number) => {
    const setter = type === 'entry' ? setEntryRules : setExitRules
    setter((rows) => rows.map((row, i) => i === index ? { ...row, [key]: value } : row))
  }
  const removeRule = (type: 'entry' | 'exit', index: number) => {
    const setter = type === 'entry' ? setEntryRules : setExitRules
    setter((rows) => rows.length > 1 ? rows.filter((_, i) => i !== index) : rows)
  }
  const encodeRules = (rules: Rule[], logic: 'AND' | 'OR') => ({
    logic,
    conditions: rules.map((rule) => ({
      left: {
        type: 'indicator', name: rule.indicator,
        parameters: (() => {
          const parameters: Record<string, string | number> = { ...(indicators.find((item) => item.name === rule.indicator)?.default_parameters ?? {}) }
          if ('period' in parameters) parameters.period = rule.period
          return parameters
        })(),
      },
      operator: rule.operator,
      right: { type: 'constant', value: rule.value },
    })),
  })
  const saveAndRun = async () => {
    setBusy(true); setNotice('')
    try {
      const saved = await api<AnyRecord>('/api/v1/strategies', { method: 'POST', body: JSON.stringify({
        schema_version: '1.0', name: strategyName, description: 'Created in the Quantlab visual strategy builder.',
        universe: { name: 'NIFTY500_USER_SEED', version: 'user-seed-498-v1', mode: 'current_constituents', symbols: [], survivorship_biased: true, completeness: 'incomplete_user_seed' },
        entry: encodeRules(entryRules, entryLogic), exit: encodeRules(exitRules, exitLogic),
      }) })
      setStrategies((items) => [saved, ...items])
      const result = await api<AnyRecord>('/api/v1/backtests/run', { method: 'POST', body: JSON.stringify({ strategy_id: saved.id, ...runForm }) })
      setActiveRun(result.backtest_run_id); setPage('Backtest Results')
      setNotice(`Backtest #${result.backtest_run_id} completed. ${result.data_warnings?.join(' ') ?? ''}`)
      await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const loadRun = async (runId: number) => { setActiveRun(runId); setPage('Backtest Results') }
  const runWalkForward = async () => {
    setBusy(true); setNotice('')
    try {
      const ids = wfForm.ids.split(',').map(Number).filter(Number.isFinite)
      const result = await api<AnyRecord>('/api/v1/validation/walk-forward', { method: 'POST', body: JSON.stringify({ backtest_run_ids: ids, train_size: Number(wfForm.train_size), test_size: Number(wfForm.test_size), step_size: Number(wfForm.step_size), objective: wfForm.objective, expanding: true, gap: 0, max_folds: 10 }) })
      setWfResult(result); await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const runValidation = async () => {
    setBusy(true); setNotice('')
    try {
      const ids = validationIds.split(',').map(Number).filter(Number.isFinite)
      let endpoint = `/api/v1/validation/${validationMethod}`
      let body: AnyRecord
      if (validationMethod === 'dsr') body = { backtest_run_id: ids[0], number_of_trials: Math.max(ids.length, 1) }
      else if (validationMethod === 'parameter-sensitivity') body = { backtest_run_ids: ids, parameter_path: 'entry.conditions.0.left.parameters.period', metric: 'sharpe' }
      else if (validationMethod === 'timeseries-cv') body = { backtest_run_id: ids[0], n_splits: 5 }
      else if (validationMethod === 'purged-cv') body = { backtest_run_id: ids[0], n_splits: 5 }
      else body = { backtest_run_ids: ids, n_blocks: 8 }
      const result = await api<AnyRecord>(endpoint, { method: 'POST', body: JSON.stringify(body) })
      setValidationResult(result); await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const runComparison = async () => {
    setBusy(true)
    try {
      const ids = compareIds.split(',').map(Number).filter(Number.isFinite)
      const items = await Promise.all(ids.map(async (id) => ({ id, ...(await api<AnyRecord>(`/api/v1/backtests/${id}`)) })))
      setCompareRows(items)
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }

  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark"><Activity size={19} /></div><span>quant<span className="brand-light">lab</span></span><span className="brand-version">RESEARCH</span></div>
      <div className="workspace-select"><div className="workspace-avatar">V</div><div className="workspace-copy"><strong>Personal workspace</strong><span>Local research</span></div><ChevronDown size={15} /></div>
      <nav>{groupedNavigation.map((section) => <div className="nav-section" key={section}><div className="nav-label">{section}</div>{navigation.filter((item) => item.section === section).map(({ label, icon: Icon }) => <button className={`nav-item ${page === label ? 'active' : ''}`} key={label} onClick={() => setPage(label)}><Icon size={17} /><span>{label}</span>{label === 'Validation Lab' && validationRuns.length > 0 && <small>{validationRuns.length}</small>}</button>)}</div>)}</nav>
      <div className="sidebar-bottom"><div className="storage-card"><div className="storage-head"><Database size={15} /><span>DATA COVERAGE</span></div><strong>{status?.security_count ?? '—'} <em>securities</em></strong><div className="storage-progress"><span style={{ width: `${Math.min(100, (status?.security_count ?? 0) / 5)}%` }} /></div><p>{status?.price_row_count?.toLocaleString?.() ?? '—'} daily bars stored</p></div><button className="nav-item"><Settings2 size={17} /><span>Settings</span></button><div className="profile"><div className="profile-avatar">VC</div><div><strong>Vinayak C.</strong><span>Quant researcher</span></div><CircleHelp size={17} /></div></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="breadcrumb">Workspace <span>/</span> <strong>{page}</strong></div><div className="top-actions"><div className="market-status"><span className="status-dot" /> DATA API <b>CONNECTED</b></div><button className="icon-button" aria-label="Search"><Search size={17} /></button><button className="avatar-small">VC</button></div></header>
      <div className="content-wrap">
        <div className="page-heading"><div><div className="eyebrow"><Sparkles size={13} /> QUANT RESEARCH WORKSPACE</div><h1>{page === 'Overview' ? 'Good research starts here.' : page}</h1><p>{page === 'Overview' ? 'Build, test, and validate systematic strategies on Indian equity data.' : page === 'Strategy Builder' ? 'Compose causal entry and exit rules, then run a reproducible backtest.' : page === 'Walk-Forward' ? 'Select candidates in sample. Measure only what happens after the cutoff.' : 'Review saved experiments and research diagnostics.'}</p></div><div className="heading-actions"><span className="date-chip"><Clock3 size={14} /> {new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })}</span><button className="button secondary" onClick={() => void refresh()}><RefreshCw size={15} /> Refresh</button></div></div>
        {notice && <div className="notice"><span>{notice}</span><button onClick={() => setNotice('')}>×</button></div>}
        {page === 'Overview' && <>
          <div className="welcome-panel"><div className="welcome-glow" /><div className="welcome-copy"><div className="eyebrow light"><span className="live-pill">RESEARCH READY</span> YOUR WORKSPACE</div><h2>Turn a hypothesis into<br /><span>a measured strategy.</span></h2><p>Start with a rule, test it against stored market history, then challenge the result with out-of-sample validation.</p><button className="button primary" onClick={() => setPage('Strategy Builder')}>Build a strategy <ArrowUpRight size={16} /></button></div><div className="welcome-art"><div className="art-orbit orbit-one" /><div className="art-orbit orbit-two" /><div className="art-core"><Activity size={32} /></div><div className="art-tag tag-a">NO LOOK-AHEAD</div><div className="art-tag tag-b">DAILY OHLCV</div><div className="art-line line-a" /><div className="art-line line-b" /></div></div>
          <div className="metric-grid"><MetricCard label="Saved strategies" value={strategies.length} change="RULE SETS" icon={FlaskConical} tone="violet" /><MetricCard label="Backtest runs" value={runs.length} change="COMPLETED" icon={FileChartColumn} tone="blue" /><MetricCard label="Validation studies" value={validationRuns.length} change="ROBUSTNESS" icon={ShieldCheck} tone="green" /><MetricCard label="Universe coverage" value={status?.security_count ?? '—'} change="498 SEED NAMES" icon={Boxes} tone="amber" /></div>
          <div className="dashboard-grid"><section className="panel performance-panel"><PanelHeading title="Latest portfolio curve" subtitle={activeRun ? `Backtest #${activeRun}` : 'Select a completed run to inspect its equity curve'} action={activeRun ? 'VIEW RESULTS' : undefined} onAction={() => setPage('Backtest Results')} /><div className="chart-legend"><span><i className="legend-dot cyan" /> Portfolio value</span><span className="chart-range">{activeRun ? `${chartData[0]?.date ?? ''} — ${chartData[chartData.length - 1]?.date ?? ''}` : 'No run selected'}</span></div>{activeRun && chartData.length ? <Suspense fallback={<div className="chart-area" />}><EquityChart data={chartData} /></Suspense> : <EmptyChart onClick={() => setPage('Strategy Builder')} />}</section><section className="panel activity-panel"><PanelHeading title="Recent backtests" subtitle="Your latest research runs" action="VIEW ALL" onAction={() => setPage('Backtest Results')} />{runs.slice(0, 5).map((run) => <button className="run-row" key={run.id} onClick={() => void loadRun(run.id)}><div className="run-icon"><LineChart size={16} /></div><div className="run-info"><strong>Backtest #{run.id}</strong><span>{run.start_date} → {run.end_date}</span></div><span className={`run-status ${run.status}`}>{run.status}</span><ArrowUpRight size={15} className="row-arrow" /></button>)}{runs.length === 0 && <EmptyRows text="No completed backtests yet." />}</section></div>
          <div className="bottom-grid"><section className="panel"><PanelHeading title="Saved strategies" subtitle="Reusable, versioned rule configurations" action="OPEN BUILDER" onAction={() => setPage('Strategy Builder')} />{strategies.slice(0, 4).map((strategy) => <div className="strategy-row" key={strategy.id}><span className="strategy-mark"><Activity size={15} /></span><div><strong>{strategy.name}</strong><span>Updated {new Date(strategy.updated_at).toLocaleDateString()}</span></div><span className="tiny-tag">STRATEGY</span></div>)}{strategies.length === 0 && <EmptyRows text="Save a strategy to see it here." />}</section><section className="panel note-panel"><div className="note-icon"><ShieldCheck size={18} /></div><div><div className="note-title">Research data note</div><p>The supplied Nifty 500 seed contains 498 current symbols. It is incomplete and survivorship-biased; it does not represent historical index membership.</p><button onClick={() => setPage('Validation Lab')}>Read validation notes <ArrowUpRight size={14} /></button></div></section></div>
        </>}
        {page === 'Strategy Builder' && <div className="builder-layout"><section className="panel builder-main"><div className="section-top"><div><div className="eyebrow">VISUAL RULE EDITOR</div><h2>Define your strategy</h2></div><span className="schema-tag">SCHEMA 1.0</span></div><label className="field-label">STRATEGY NAME<input className="text-input" value={strategyName} onChange={(e) => setStrategyName(e.target.value)} /></label><RuleEditor title="ENTRY CONDITIONS" subtitle="Rules use information available at the decision date." rules={entryRules} logic={entryLogic} onLogicChange={setEntryLogic} indicators={usableIndicators} onAdd={() => addRule('entry')} onChange={(i, key, value) => updateRule('entry', i, key, value)} onRemove={(i) => removeRule('entry', i)} /><RuleEditor title="EXIT CONDITIONS" subtitle="Exit rules are evaluated daily; fills occur on the next available session." rules={exitRules} logic={exitLogic} onLogicChange={setExitLogic} indicators={usableIndicators} onAdd={() => addRule('exit')} onChange={(i, key, value) => updateRule('exit', i, key, value)} onRemove={(i) => removeRule('exit', i)} /><div className="form-divider" /><div className="section-top"><div><div className="eyebrow">PORTFOLIO & PERIOD</div><h2>Backtest settings</h2></div><WalletCards size={19} className="muted-icon" /></div><div className="field-grid"><label className="field-label">UNIVERSE<select className="text-input" disabled><option>Nifty 500 · user seed (498)</option></select></label><label className="field-label">REBALANCE<select className="text-input" value={runForm.rebalance_frequency} onChange={(e) => setRunForm({ ...runForm, rebalance_frequency: e.target.value })}><option value="quarterly">Quarterly</option><option value="semiannual">Semiannual</option></select></label><label className="field-label">START DATE<input className="text-input" type="date" value={runForm.start_date} onChange={(e) => setRunForm({ ...runForm, start_date: e.target.value })} /></label><label className="field-label">END DATE<input className="text-input" type="date" value={runForm.end_date} onChange={(e) => setRunForm({ ...runForm, end_date: e.target.value })} /></label><label className="field-label">INITIAL CAPITAL (₹)<input className="text-input" type="number" min="1" value={runForm.initial_capital} onChange={(e) => setRunForm({ ...runForm, initial_capital: Number(e.target.value) })} /></label><label className="field-label">ALLOCATION<select className="text-input" disabled><option>Equal weight · default</option></select></label></div><div className="builder-footer"><span><ShieldCheck size={15} /> Signals use next-session open execution</span><button className="button primary" onClick={() => void saveAndRun()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <Activity size={16} />} Save & run backtest</button></div></section><aside className="builder-aside"><section className="panel"><PanelHeading title="Indicator library" subtitle={`${indicators.length} causal daily-bar indicators`} />{indicators.slice(0, 8).map((indicator) => <div className="indicator-row" key={indicator.name}><span className="indicator-dot" /><div><strong>{indicator.name}</strong><span>{indicator.description}</span></div></div>)}<div className="library-foot">Indicator definitions are served by the backend.</div></section><div className="method-card"><ShieldCheck size={18} /><strong>Built for honest research</strong><p>Signals are generated on daily bars. The engine executes at the next available open and applies configured transaction costs.</p></div></aside></div>}
        {page === 'Backtest Results' && <ResultsPage runs={runs} activeRun={activeRun} onSelect={(id) => void loadRun(id)} chartData={chartData} metrics={latestMetric} equity={equity} />}
        {page === 'Walk-Forward' && <div className="research-layout"><section className="panel form-panel"><PanelHeading title="Walk-forward replay" subtitle="Train on earlier windows; replay the selected strategy later." /><label className="field-label">CANDIDATE BACKTEST IDS<input className="text-input" placeholder="e.g. 12, 14, 18" value={wfForm.ids} onChange={(e) => setWfForm({ ...wfForm, ids: e.target.value })} /><small>Candidate runs must share execution and cost settings.</small></label><div className="field-grid"><NumberField label="TRAIN OBSERVATIONS" value={wfForm.train_size} onChange={(n) => setWfForm({ ...wfForm, train_size: n })} /><NumberField label="TEST OBSERVATIONS" value={wfForm.test_size} onChange={(n) => setWfForm({ ...wfForm, test_size: n })} /><NumberField label="STEP SIZE" value={wfForm.step_size} onChange={(n) => setWfForm({ ...wfForm, step_size: n })} /><label className="field-label">SELECTION OBJECTIVE<select className="text-input" value={wfForm.objective} onChange={(e) => setWfForm({ ...wfForm, objective: e.target.value })}><option value="sharpe">Sharpe ratio</option><option value="total_return">Total return</option></select></label></div><div className="callout"><ShieldCheck size={16} /><span>Each fold reruns candidates in sample, then resets to cash for OOS and liquidates at fold end with configured costs.</span></div><button className="button primary" onClick={() => void runWalkForward()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Run walk-forward</button></section><section className="panel"><PanelHeading title="Walk-forward result" subtitle={wfResult ? `Validation #${wfResult.id}` : 'Fold-by-fold out-of-sample performance'} />{wfResult ? <WfReport result={wfResult} /> : <EmptyRows text="Configure candidates and run a walk-forward replay." />}</section></div>}
        {page === 'Validation Lab' && <div className="research-layout"><section className="panel form-panel"><PanelHeading title="Robustness diagnostics" subtitle="Choose an analysis for existing backtest outputs." /><label className="field-label">METHOD<select className="text-input" value={validationMethod} onChange={(e) => setValidationMethod(e.target.value)}><option value="pbo">Probability of Backtest Overfitting</option><option value="dsr">Deflated Sharpe Ratio</option><option value="timeseries-cv">Time series CV</option><option value="purged-cv">Purged K-Fold</option><option value="parameter-sensitivity">Parameter sensitivity</option></select></label><label className="field-label">BACKTEST IDS<input className="text-input" placeholder="e.g. 12, 14" value={validationIds} onChange={(e) => setValidationIds(e.target.value)} /><small>For DSR and single-run CV methods, the first ID is used.</small></label><div className="callout"><BookOpen size={16} /><span>PBO and DSR are only meaningful when the supplied candidate and trial counts reflect everything explored.</span></div><button className="button primary" onClick={() => void runValidation()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <ShieldCheck size={16} />} Run diagnostic</button></section><section className="panel"><PanelHeading title="Analysis output" subtitle="Saved diagnostic result" />{validationResult ? <pre className="json-output">{JSON.stringify(validationResult.results, null, 2)}</pre> : <EmptyRows text="Run a diagnostic to see its interpretation and metrics." />}</section><section className="panel recent-validation"><PanelHeading title="Recent validation runs" subtitle="Persisted analyses" />{validationRuns.slice(0, 6).map((row) => <div className="validation-row" key={row.id}><span className="run-icon"><ShieldCheck size={15} /></span><div><strong>#{row.id} · {row.validation_method.replace(/_/g, ' ')}</strong><span>{new Date(row.created_at).toLocaleString()}</span></div></div>)}</section></div>}
        {page === 'Compare' && <section className="panel compare-panel"><PanelHeading title="Strategy comparison" subtitle="Compare saved backtest metrics side by side." /><div className="compare-controls"><input className="text-input" placeholder="Backtest IDs, e.g. 4, 7, 9" value={compareIds} onChange={(e) => setCompareIds(e.target.value)} /><button className="button primary" onClick={() => void runComparison()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={15} /> : <BarChart3 size={15} />} Compare runs</button></div>{compareRows.length > 0 ? <div className="table-scroll"><table><thead><tr><th>RUN</th><th>STRATEGY</th><th>PERIOD</th><th>CAGR</th><th>SHARPE</th><th>SORTINO</th><th>MAX DD</th><th>TURNOVER</th></tr></thead><tbody>{compareRows.map((row) => <tr key={row.id}><td className="mono">#{row.id}</td><td>Strategy #{row.strategy_id}</td><td>{row.start_date} — {row.end_date}</td><td>{fmtPct(row.metrics?.cagr)}</td><td>{fmtNum(row.metrics?.sharpe)}</td><td>{fmtNum(row.metrics?.sortino)}</td><td className="negative">{fmtPct(row.metrics?.maximum_drawdown)}</td><td>{fmtNum(row.metrics?.turnover)}</td></tr>)}</tbody></table></div> : <EmptyRows text="Enter completed backtest IDs to compare their saved performance metrics." />}</section>}
        <footer className="footer"><span>QUANTLAB RESEARCH PLATFORM</span><span>Local mode <i className="status-dot" /> · Historical data quality matters</span></footer>
      </div>
    </main>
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
function ChartView({ data }: { data: { date: string; value: number }[] }) {
  return <Suspense fallback={<div className="chart-area" />}><EquityChart data={data} /></Suspense>
}
function RuleEditor({ title, subtitle, rules, logic, onLogicChange, indicators, onAdd, onChange, onRemove }: { title: string; subtitle: string; rules: Rule[]; logic: 'AND' | 'OR'; onLogicChange: (logic: 'AND' | 'OR') => void; indicators: string[]; onAdd: () => void; onChange: (index: number, key: keyof Rule, value: string | number) => void; onRemove: (index: number) => void }) {
  const list = indicators.length ? indicators : ['RSI', 'SMA', 'EMA', 'MACD']
  return <div className="rule-section">
    <div className="rule-heading"><div><div className="eyebrow">{title}</div><p>{subtitle}</p></div><button className="button small secondary" onClick={onAdd}><Plus size={14} /> Add rule</button></div>
    <div className="rules-list">{rules.map((rule, index) => <div className="rule-group" key={`${title}-${index}`}>
      <div className="rule-line"><div className="rule-index">{String(index + 1).padStart(2, '0')}</div>
        <select className="rule-select indicator-select" value={rule.indicator} onChange={(e) => onChange(index, 'indicator', e.target.value)}>{list.map((name) => <option key={name}>{name}</option>)}</select>
        <span className="rule-open">(</span><input className="rule-period" aria-label="Indicator period" type="number" min="1" value={rule.period} onChange={(e) => onChange(index, 'period', Number(e.target.value))} /><span className="rule-close">)</span>
        <select className="rule-select operator-select" value={rule.operator} onChange={(e) => onChange(index, 'operator', e.target.value)}><option>&gt;</option><option>&gt;=</option><option>&lt;</option><option>&lt;=</option><option>==</option><option value="crosses_above">crosses above</option><option value="crosses_below">crosses below</option></select>
        <input className="rule-value" type="number" value={rule.value} onChange={(e) => onChange(index, 'value', Number(e.target.value))} /><button className="remove-rule" aria-label="Remove condition" onClick={() => onRemove(index)}><Trash2 size={15} /></button>
      </div>{index < rules.length - 1 && <div className="logic-connector"><select aria-label="Condition logic" value={logic} onChange={(event) => onLogicChange(event.target.value as 'AND' | 'OR')}><option>AND</option><option>OR</option></select></div>}
    </div>)}</div>
  </div>
}
function ResultsPage({ runs, activeRun, onSelect, chartData, metrics, equity }: { runs: AnyRecord[]; activeRun: number | null; onSelect: (id: number) => void; chartData: { date: string; value: number }[]; metrics: AnyRecord | null; equity: AnyRecord[] }) {
  return <><section className="panel results-toolbar"><div><div className="eyebrow">BACKTEST OUTPUT</div><h2>{activeRun ? `Backtest #${activeRun}` : 'Choose a backtest run'}</h2></div><select className="text-input run-picker" value={activeRun ?? ''} onChange={(e) => onSelect(Number(e.target.value))}><option value="" disabled>Select completed run</option>{runs.map((run) => <option value={run.id} key={run.id}>#{run.id} · {run.start_date} to {run.end_date}</option>)}</select></section>{metrics && <div className="metric-grid results-metrics"><MetricValue label="TOTAL RETURN" value={fmtPct(metrics.total_return)} tone="positive" /><MetricValue label="CAGR" value={fmtPct(metrics.cagr)} /><MetricValue label="SHARPE RATIO" value={fmtNum(metrics.sharpe)} /><MetricValue label="SORTINO RATIO" value={fmtNum(metrics.sortino)} /><MetricValue label="MAX DRAWDOWN" value={fmtPct(metrics.maximum_drawdown)} tone="negative" /><MetricValue label="TURNOVER" value={fmtNum(metrics.turnover)} /></div>}<section className="panel result-chart-panel"><PanelHeading title="Portfolio value" subtitle={equity.length ? `${equity.length.toLocaleString()} daily observations · fees and slippage included` : 'Daily equity curve and benchmark series'} />{chartData.length ? <ChartView data={chartData} /> : <EmptyRows text="Select a backtest run to load its equity curve." />}</section><div className="bottom-grid"><section className="panel"><PanelHeading title="Run details" subtitle="Stored execution configuration" />{activeRun && <div className="details-grid"><span>Run ID</span><strong>#{activeRun}</strong><span>Trading days</span><strong>{equity.length}</strong><span>Total trades</span><strong>{metrics?.total_trades ?? '—'}</strong><span>Win rate</span><strong>{fmtPct(metrics?.win_rate)}</strong><span>Profit factor</span><strong>{fmtNum(metrics?.profit_factor)}</strong></div>}</section><section className="method-card"><ShieldCheck size={18} /><strong>Execution assumptions</strong><p>Signals evaluated on close fill at next available open. Review each run's configured costs and stored warnings before interpreting results.</p></section></div></>
}
function MetricValue({ label, value, tone }: { label: string; value: string; tone?: string }) { return <div className="metric-card compact"><div className="metric-label">{label}</div><div className={`metric-value ${tone ?? ''}`}>{value}</div><div className="metric-caption">SAVED BACKTEST</div></div> }
function NumberField({ label, value, onChange }: { label: string; value: number; onChange: (value: number) => void }) { return <label className="field-label">{label}<input className="text-input" type="number" min="1" value={value} onChange={(e) => onChange(Number(e.target.value))} /></label> }
function WfReport({ result }: { result: AnyRecord }) {
  const report = result.results
  const combined = report?.combined_oos?.metrics
  return <><div className="wf-summary"><div><span>COMBINED OOS RETURN</span><strong>{fmtPct(combined?.total_return)}</strong></div><div><span>OOS SHARPE</span><strong>{fmtNum(combined?.sharpe)}</strong></div><div><span>MAX DRAWDOWN</span><strong className="negative">{fmtPct(combined?.max_drawdown)}</strong></div></div><div className="fold-list">{report?.folds?.map((fold: AnyRecord) => <div className="fold-card" key={fold.fold}><div className="fold-number">{String(fold.fold).padStart(2, '0')}</div><div className="fold-dates"><strong>{fold.test_start} → {fold.test_end}</strong><span>Train through {fold.training_end} · candidate #{fold.selected_candidate_run_id}</span></div><div className="fold-sharpe"><span>OOS SHARPE</span><strong>{fmtNum(fold.oos_metrics?.sharpe)}</strong></div></div>)}</div><p className="interpretation">{report?.interpretation}</p></>
}
function fmtPct(value: unknown) { return typeof value === 'number' ? `${(value * 100).toFixed(2)}%` : '—' }
function fmtNum(value: unknown) { return typeof value === 'number' ? value.toFixed(2) : '—' }
