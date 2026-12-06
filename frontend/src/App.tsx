import { lazy, Suspense, useEffect, useState } from 'react'
import { Activity, ArrowUpRight, BarChart3, BookOpen, Boxes, ChevronDown, CircleHelp, Clock3, Database, FileChartColumn, FlaskConical, LayoutDashboard, LineChart, LoaderCircle, RefreshCw, Search, Settings2, ShieldCheck, SlidersHorizontal, Sparkles, WalletCards } from 'lucide-react'

const EquityChart = lazy(() => import('./EquityChart'))

const API = import.meta.env.VITE_API_BASE_URL ?? 'http://localhost:8000'
type Page = 'Overview' | 'Strategy Builder' | 'Backtest Results' | 'Walk-Forward' | 'Validation Lab' | 'Compare'
type AnyRecord = Record<string, any>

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


export default function App() {
  const [page, setPage] = useState<Page>('Overview')
  const [strategies, setStrategies] = useState<AnyRecord[]>([])
  const [runs, setRuns] = useState<AnyRecord[]>([])
  const [indicatorDefinitions, setIndicatorDefinitions] = useState<AnyRecord[]>([])
  const [entryIndicator, setEntryIndicator] = useState('RSI')
  const [exitIndicator, setExitIndicator] = useState('RSI')
  const [entryThreshold, setEntryThreshold] = useState(50)
  const [exitThreshold, setExitThreshold] = useState(45)
  const [entryParameters, setEntryParameters] = useState('{"period":14}')
  const [exitParameters, setExitParameters] = useState('{"period":14}')
  const [activeRun, setActiveRun] = useState<number | null>(null)
  const [equity, setEquity] = useState<AnyRecord[]>([])
  const [metrics, setMetrics] = useState<AnyRecord | null>(null)
  const [activeRunStatus, setActiveRunStatus] = useState<string | null>(null)
  const [rebalanceSelections, setRebalanceSelections] = useState<Record<string, string[]>>({})
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [dataImportJob, setDataImportJob] = useState<AnyRecord | null>(null)
  const [strategyName, setStrategyName] = useState('RSI momentum — Nifty 500 seed')
  const [runForm, setRunForm] = useState({ start_date: '2010-01-01', end_date: new Date().toISOString().slice(0, 10), initial_capital: 100000, rebalance_frequency: 'quarterly', benchmark_symbol: '^NSEI' })
  const [wfForm, setWfForm] = useState({ ids: '', train_size: 504, test_size: 126, step_size: 126, objective: 'sharpe' })
  const [wfResult, setWfResult] = useState<AnyRecord | null>(null)
  const [validationRuns] = useState<AnyRecord[]>([])
  const [validationMethod, setValidationMethod] = useState('timeseries-cv')
  const [validationIds, setValidationIds] = useState('')
  const [validationResult, setValidationResult] = useState<AnyRecord | null>(null)
  const [compareIds, setCompareIds] = useState('')
  const [compareRows, setCompareRows] = useState<AnyRecord[]>([])

  const refresh = async () => {
    const [strategyData, runData] = await Promise.allSettled([
      api<AnyRecord[]>('/api/v1/strategies'), api<AnyRecord[]>('/api/v1/backtests'),
    ])
    if (strategyData.status === 'fulfilled') setStrategies(strategyData.value)
    if (runData.status === 'fulfilled') setRuns(runData.value)
    try { setIndicatorDefinitions(await api<AnyRecord[]>('/api/v1/indicators')) } catch { /* API status remains visible through the main actions. */ }
  }

  useEffect(() => { void refresh() }, [])
  useEffect(() => {
    const importId = dataImportJob?.import_id
    if (!importId || !['queued', 'running'].includes(dataImportJob.status)) return
    let cancelled = false
    let timeout: number | undefined
    const poll = async () => {
      try {
        const latest = await api<AnyRecord>(`/api/v1/data/imports/${importId}`)
        if (cancelled) return
        setDataImportJob(latest)
        if (['succeeded', 'partial', 'failed'].includes(latest.status)) {
          const failedCount = latest.failed_symbol_count ?? latest.failed_symbols?.length ?? 0
          setNotice(`Price import ${latest.status}: ${latest.succeeded_symbols}/${latest.symbol_count} symbols completed${failedCount ? `; ${failedCount} failed` : ''}.`)
          await refresh()
          return
        }
        setNotice(`Importing prices: ${latest.processed_symbols}/${latest.symbol_count} symbols (${latest.progress}%). Current: ${latest.current_symbol ?? 'preparing'}.`)
        timeout = window.setTimeout(poll, 3000)
      } catch (error) {
        if (!cancelled) setNotice(`Could not check price import status: ${(error as Error).message}`)
        timeout = window.setTimeout(poll, 5000)
      }
    }
    void poll()
    return () => { cancelled = true; if (timeout) window.clearTimeout(timeout) }
  }, [dataImportJob?.import_id])
  useEffect(() => {
    if (activeRun === null) return
    let cancelled = false
    const poll = async () => {
      try {
        while (!cancelled) {
          const detail = await api<AnyRecord>(`/api/v1/backtests/${activeRun}`)
          if (cancelled) return
          setActiveRunStatus(detail.status)
          setRebalanceSelections({})
          if (detail.status === 'completed') {
            const [curve, metric, selectionPage] = await Promise.all([
              api<AnyRecord>(`/api/v1/backtests/${activeRun}/equity-curve`),
              api<AnyRecord>(`/api/v1/backtests/${activeRun}/metrics`),
              api<AnyRecord>(`/api/v1/backtests/${activeRun}/selections?limit=100`),
            ])
            if (!cancelled) { setEquity(curve.items ?? []); setMetrics(metric); setRebalanceSelections(Object.fromEntries(selectionPage.items ?? [])); setNotice(`Backtest #${activeRun} completed.`); await refresh() }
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
    setEquity([]); setMetrics(null); setActiveRunStatus('queued'); setRebalanceSelections({})
    void poll()
    return () => { cancelled = true }
  }, [activeRun])

  const latestMetric = activeRun ? metrics : null
  const chartData: { date: string; value: number }[] = equity.map((row) => ({ date: row.date.slice(0, 10), value: row.portfolio_value }))
  const groupedNavigation = ['WORKSPACE', 'RESEARCH']

  const saveAndRun = async () => {
    setBusy(true); setNotice('')
    try {
      const dataStatus = await api<AnyRecord>('/api/v1/data/status')
      if (!dataStatus.price_row_count) {
        throw new Error('No historical prices are stored in PostgreSQL yet. Import price history through /api/v1/data/download or /api/v1/data/prices/import, then run the backtest again.')
      }
      const saved = await api<AnyRecord>('/api/v1/strategies', { method: 'POST', body: JSON.stringify({
        schema_version: '1.0', name: strategyName, description: `Entry: ${entryIndicator} > ${entryThreshold}; exit: ${exitIndicator} < ${exitThreshold}.`,
        universe: { name: 'NIFTY500_USER_SEED', version: 'user-seed-498-v1', mode: 'current_constituents', symbols: [], survivorship_biased: true, completeness: 'incomplete_user_seed' },
        entry: { logic: 'AND', conditions: [{
          left: { type: 'indicator', name: entryIndicator, parameters: JSON.parse(entryParameters) },
          operator: '>', right: { type: 'constant', value: Number(entryThreshold) },
        }] },
        exit: { logic: 'AND', conditions: [{
          left: { type: 'indicator', name: exitIndicator, parameters: JSON.parse(exitParameters) },
          operator: '<', right: { type: 'constant', value: Number(exitThreshold) },
        }] },
      }) })
      setStrategies((items) => [saved, ...items])
      const result = await api<AnyRecord>('/api/v1/backtests/run', { method: 'POST', body: JSON.stringify({ strategy_id: saved.id, ...runForm, benchmark_symbol: runForm.benchmark_symbol.trim() || null }) })
      setActiveRun(result.backtest_run_id); setPage('Backtest Results')
      setNotice(`Backtest #${result.backtest_run_id} queued. Results will appear here when the worker finishes.`)
      await refresh()
    } catch (error) { setNotice((error as Error).message) }
    finally { setBusy(false) }
  }
  const queueUniverseImport = async () => {
    setBusy(true); setNotice('')
    try {
      const start = new Date(`${runForm.start_date}T00:00:00Z`)
      start.setUTCDate(start.getUTCDate() - 365)
      const result = await api<AnyRecord>('/api/v1/data/download-universe', {
        method: 'POST', body: JSON.stringify({
          start_date: start.toISOString().slice(0, 10), end_date: runForm.end_date,
          benchmark_symbol: runForm.benchmark_symbol.trim() || null,
        }),
      })
      setDataImportJob(result)
      setNotice(`Queued price import for ${result.symbol_count} symbols.`)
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
      if (validationMethod === 'cpcv' ? ids.length < 2 : ids.length !== 1) {
        throw new Error(validationMethod === 'cpcv'
          ? 'Combinatorial purged CV needs at least two completed backtest IDs.'
          : 'This validation method needs exactly one completed backtest ID.')
      }
      let endpoint = `/api/v1/validation/${validationMethod}`
      let body: AnyRecord
      if (validationMethod === 'timeseries-cv') body = { backtest_run_id: ids[0], n_splits: 5 }
      else if (validationMethod === 'purged-cv') body = { backtest_run_id: ids[0], n_splits: 5, label_horizon: 1, embargo: 1 }
      else body = { backtest_run_ids: ids, n_groups: 6, n_test_groups: 2, label_horizon: 1, embargo: 1 }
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
      <div className="sidebar-bottom"><div className="storage-card"><div className="storage-head"><Database size={15} /><span>MARKET DATA</span></div><strong>PostgreSQL <em>stored</em></strong><p>Backtests use imported historical prices.</p></div><button className="nav-item"><Settings2 size={17} /><span>Settings</span></button><div className="profile"><div className="profile-avatar">VC</div><div><strong>Vinayak C.</strong><span>Quant researcher</span></div><CircleHelp size={17} /></div></div>
    </aside>
    <main className="main-area">
      <header className="topbar"><div className="breadcrumb">Workspace <span>/</span> <strong>{page}</strong></div><div className="top-actions"><div className="market-status"><span className="status-dot" /> POSTGRESQL <b>WORKER</b></div><button className="icon-button" aria-label="Search"><Search size={17} /></button><button className="avatar-small">VC</button></div></header>
      <div className="content-wrap">
        <div className="page-heading"><div><div className="eyebrow"><Sparkles size={13} /> QUANT RESEARCH WORKSPACE</div><h1>{page === 'Overview' ? 'Good research starts here.' : page}</h1><p>{page === 'Overview' ? 'Build, test, and validate systematic strategies on Indian equity data.' : page === 'Strategy Builder' ? 'Choose any supported daily indicator and configure its parameters for entry and exit.' : page === 'Walk-Forward' ? 'Select candidates in sample. Measure only what happens after the cutoff.' : 'Review saved experiments and research diagnostics.'}</p></div><div className="heading-actions"><span className="date-chip"><Clock3 size={14} /> {new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })}</span><button className="button secondary" onClick={() => void refresh()}><RefreshCw size={15} /> Refresh</button></div></div>
        {notice && <div className="notice"><span>{notice}</span><button onClick={() => setNotice('')}>×</button></div>}
        {page === 'Overview' && <>
          <div className="welcome-panel"><div className="welcome-glow" /><div className="welcome-copy"><div className="eyebrow light"><span className="live-pill">RESEARCH READY</span> YOUR WORKSPACE</div><h2>Turn a hypothesis into<br /><span>a measured strategy.</span></h2><p>Build and validate indicator based strategies using stored historical prices.</p><button className="button primary" onClick={() => setPage('Strategy Builder')}>Build a strategy <ArrowUpRight size={16} /></button></div><div className="welcome-art"><div className="art-orbit orbit-one" /><div className="art-orbit orbit-two" /><div className="art-core"><Activity size={32} /></div><div className="art-tag tag-a">NO LOOK-AHEAD</div><div className="art-tag tag-b">DAILY OHLCV</div><div className="art-line line-a" /><div className="art-line line-b" /></div></div>
          <div className="metric-grid"><MetricCard label="Saved strategies" value={strategies.length} change="THIS SESSION" icon={FlaskConical} tone="violet" /><MetricCard label="Backtest runs" value={runs.length} change="THIS SESSION" icon={FileChartColumn} tone="blue" /><MetricCard label="Supported indicators" value={indicatorDefinitions.length} change="AVAILABLE" icon={ShieldCheck} tone="green" /><MetricCard label="Universe symbols" value={498} change="SUPPLIED SEED" icon={Boxes} tone="amber" /></div>
          <div className="dashboard-grid"><section className="panel performance-panel"><PanelHeading title="Latest portfolio curve" subtitle={activeRun ? `Backtest #${activeRun}` : 'Select a completed run to inspect its equity curve'} action={activeRun ? 'VIEW RESULTS' : undefined} onAction={() => setPage('Backtest Results')} /><div className="chart-legend"><span><i className="legend-dot cyan" /> Portfolio value</span><span className="chart-range">{activeRun ? `${chartData[0]?.date ?? ''} — ${chartData[chartData.length - 1]?.date ?? ''}` : 'No run selected'}</span></div>{activeRun && chartData.length ? <Suspense fallback={<div className="chart-area" />}><EquityChart data={chartData} /></Suspense> : <EmptyChart onClick={() => setPage('Strategy Builder')} />}</section><section className="panel activity-panel"><PanelHeading title="Recent backtests" subtitle="Your latest research runs" action="VIEW ALL" onAction={() => setPage('Backtest Results')} />{runs.slice(0, 5).map((run) => <button className="run-row" key={run.id} onClick={() => void loadRun(run.id)}><div className="run-icon"><LineChart size={16} /></div><div className="run-info"><strong>Backtest #{run.id}</strong><span>{run.start_date} → {run.end_date}</span></div><span className={`run-status ${run.status}`}>{run.status}</span><ArrowUpRight size={15} className="row-arrow" /></button>)}{runs.length === 0 && <EmptyRows text="No completed backtests yet." />}</section></div>
          <div className="bottom-grid"><section className="panel"><PanelHeading title="Saved strategies" subtitle="Saved in PostgreSQL" action="OPEN BUILDER" onAction={() => setPage('Strategy Builder')} />{strategies.slice(0, 4).map((strategy) => <div className="strategy-row" key={strategy.id}><span className="strategy-mark"><Activity size={15} /></span><div><strong>{strategy.name}</strong><span>{new Date(strategy.updated_at).toLocaleDateString()}</span></div><span className="tiny-tag">STRATEGY</span></div>)}{strategies.length === 0 && <EmptyRows text="Save a strategy to see it here." />}</section><section className="panel note-panel"><div className="note-icon"><ShieldCheck size={18} /></div><div><div className="note-title">Stored market data</div><p>Backtests use stored prices and run in a worker. The strategy applies your selected indicators at each rebalance date.</p></div></section></div>
        </>}
        {page === 'Strategy Builder' && <div className="builder-layout"><section className="panel builder-main"><div className="section-top"><div><div className="eyebrow">INDICATOR STRATEGY BUILDER</div><h2>Choose indicators and backtest settings</h2><p className="fixed-period-note">Choose any registered indicator for entry and exit rules. Configure indicator parameters as JSON.</p></div><span className="schema-tag">POSTGRESQL</span></div><label className="field-label">STRATEGY NAME<input className="text-input" value={strategyName} onChange={(e) => setStrategyName(e.target.value)} /></label><div className="callout"><Boxes size={16} /><span>Import the bundled 498-symbol universe and benchmark before running. A separate data worker downloads prices in the background.</span></div><div className="field-grid indicator-rule-grid">
              <label className="field-label">ENTRY INDICATOR<select className="text-input" value={entryIndicator} onChange={(e) => { const name = e.target.value; setEntryIndicator(name); const definition = indicatorDefinitions.find((item) => item.name === name); setEntryParameters(JSON.stringify(definition?.default_parameters ?? {}, null, 2)) }}>{indicatorDefinitions.map((item) => <option value={item.name} key={item.name}>{item.name}</option>)}</select></label>
              <label className="field-label">ENTRY THRESHOLD<input className="text-input" type="number" value={entryThreshold} onChange={(e) => setEntryThreshold(Number(e.target.value))} /></label>
              <label className="field-label">ENTRY PARAMETERS (JSON)<textarea className="text-input indicator-parameters" value={entryParameters} onChange={(e) => setEntryParameters(e.target.value)} /></label>
              <label className="field-label">EXIT INDICATOR<select className="text-input" value={exitIndicator} onChange={(e) => { const name = e.target.value; setExitIndicator(name); const definition = indicatorDefinitions.find((item) => item.name === name); setExitParameters(JSON.stringify(definition?.default_parameters ?? {}, null, 2)) }}>{indicatorDefinitions.map((item) => <option value={item.name} key={item.name}>{item.name}</option>)}</select></label>
              <label className="field-label">EXIT THRESHOLD<input className="text-input" type="number" value={exitThreshold} onChange={(e) => setExitThreshold(Number(e.target.value))} /></label>
              <label className="field-label">EXIT PARAMETERS (JSON)<textarea className="text-input indicator-parameters" value={exitParameters} onChange={(e) => setExitParameters(e.target.value)} /></label>
            </div><div className="form-divider" /><div className="section-top"><div><div className="eyebrow">PORTFOLIO & PERIOD</div><h2>Backtest settings</h2></div><WalletCards size={19} className="muted-icon" /></div><div className="field-grid"><label className="field-label">REBALANCE<select className="text-input" value={runForm.rebalance_frequency} onChange={(e) => setRunForm({ ...runForm, rebalance_frequency: e.target.value })}><option value="quarterly">Quarterly</option><option value="semiannual">Semiannual</option></select></label><label className="field-label">START DATE<input className="text-input" type="date" value={runForm.start_date} onChange={(e) => setRunForm({ ...runForm, start_date: e.target.value })} /></label><label className="field-label">END DATE<input className="text-input" type="date" value={runForm.end_date} onChange={(e) => setRunForm({ ...runForm, end_date: e.target.value })} /></label><label className="field-label">INITIAL CAPITAL (₹)<input className="text-input" type="number" min="1" value={runForm.initial_capital} onChange={(e) => setRunForm({ ...runForm, initial_capital: Number(e.target.value) })} /></label><label className="field-label">BENCHMARK SYMBOL<input className="text-input" value={runForm.benchmark_symbol} onChange={(e) => setRunForm({ ...runForm, benchmark_symbol: e.target.value })} /></label></div><div className="builder-footer"><span><ShieldCheck size={15} /> Uses stored prices in PostgreSQL</span><div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}><button className="button secondary" onClick={() => void queueUniverseImport()} disabled={busy || ["queued", "running"].includes(dataImportJob?.status)}>{busy ? <LoaderCircle className="spin" size={16} /> : <Database size={16} />} {["queued", "running"].includes(dataImportJob?.status) ? `Importing ${dataImportJob?.progress ?? 0}%` : "Import Nifty 500 data"}</button><button className="button primary" onClick={() => void saveAndRun()} disabled={busy || ["queued", "running"].includes(dataImportJob?.status)}>{busy ? <LoaderCircle className="spin" size={16} /> : <Activity size={16} />} Run backtest</button></div></div></section><aside className="builder-aside"><section className="panel"><PanelHeading title="Selected rules" subtitle="Applied to stored daily price data" /><div className="indicator-row"><span className="indicator-dot" /><div><strong>{entryIndicator} entry · {exitIndicator} exit</strong><span>Indicators calculate over each security’s historical bars.</span></div></div></section><div className="method-card"><ShieldCheck size={18} /><strong>Persisted run output</strong><p>Jobs and results remain available across API restarts.</p></div></aside></div>}
        {page === 'Backtest Results' && <ResultsPage runs={runs} activeRun={activeRun} status={activeRunStatus} rebalanceSelections={rebalanceSelections} onSelect={(id) => void loadRun(id)} chartData={chartData} metrics={latestMetric} equity={equity} />}
        {page === 'Walk-Forward' && <div className="research-layout"><section className="panel form-panel"><PanelHeading title="Walk-forward replay" subtitle="Train on earlier windows; replay the selected strategy later." /><label className="field-label">CANDIDATE BACKTEST IDS<input className="text-input" placeholder="e.g. 12, 14, 18" value={wfForm.ids} onChange={(e) => setWfForm({ ...wfForm, ids: e.target.value })} /><small>Candidate runs must share execution and cost settings.</small></label><div className="field-grid"><NumberField label="TRAIN OBSERVATIONS" value={wfForm.train_size} onChange={(n) => setWfForm({ ...wfForm, train_size: n })} /><NumberField label="TEST OBSERVATIONS" value={wfForm.test_size} onChange={(n) => setWfForm({ ...wfForm, test_size: n })} /><NumberField label="STEP SIZE" value={wfForm.step_size} onChange={(n) => setWfForm({ ...wfForm, step_size: n })} /><label className="field-label">SELECTION OBJECTIVE<select className="text-input" value={wfForm.objective} onChange={(e) => setWfForm({ ...wfForm, objective: e.target.value })}><option value="sharpe">Sharpe ratio</option><option value="total_return">Total return</option></select></label></div><div className="callout"><ShieldCheck size={16} /><span>Each fold reruns candidates in sample, then resets to cash for OOS and liquidates at fold end with configured costs.</span></div><button className="button primary" onClick={() => void runWalkForward()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <RefreshCw size={16} />} Run walk-forward</button></section><section className="panel"><PanelHeading title="Walk-forward result" subtitle={wfResult ? `Validation #${wfResult.id}` : 'Fold-by-fold out-of-sample performance'} />{wfResult ? <WfReport result={wfResult} /> : <EmptyRows text="Configure candidates and run a walk-forward replay." />}</section></div>}
        {page === 'Validation Lab' && <div className="research-layout"><section className="panel form-panel"><PanelHeading title="Cross-validation" subtitle="Choose one of three validation methods for saved backtest returns." /><label className="field-label">METHOD<select className="text-input" value={validationMethod} onChange={(e) => setValidationMethod(e.target.value)}><option value="timeseries-cv">Time series split</option><option value="purged-cv">Purged K-Fold</option><option value="cpcv">Combinatorial purged CV</option></select></label><label className="field-label">BACKTEST IDS<input className="text-input" placeholder={validationMethod === 'cpcv' ? 'e.g. 12, 14, 18' : 'e.g. 12'} value={validationIds} onChange={(e) => setValidationIds(e.target.value)} /><small>{validationMethod === 'cpcv' ? 'Provide at least two completed candidate runs.' : 'Provide one completed backtest run.'}</small></label><div className="callout"><BookOpen size={16} /><span>All methods operate on persisted daily returns. Purging and embargo reduce overlap between train and test labels.</span></div><button className="button primary" onClick={() => void runValidation()} disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <ShieldCheck size={16} />} Run cross-validation</button></section><section className="panel"><PanelHeading title="Analysis output" subtitle="Saved cross-validation result" />{validationResult ? <pre className="json-output">{JSON.stringify(validationResult.results, null, 2)}</pre> : <EmptyRows text="Run a cross-validation method to see fold metrics." />}</section><section className="panel recent-validation"><PanelHeading title="Recent validation runs" subtitle="Persisted analyses" />{validationRuns.slice(0, 6).map((row) => <div className="validation-row" key={row.id}><span className="run-icon"><ShieldCheck size={15} /></span><div><strong>#{row.id} · {row.validation_method.replace(/_/g, ' ')}</strong><span>{new Date(row.created_at).toLocaleString()}</span></div></div>)}</section></div>}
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
function ResultsPage({ runs, activeRun, status, rebalanceSelections, onSelect, chartData, metrics, equity }: { runs: AnyRecord[]; activeRun: number | null; status: string | null; rebalanceSelections: Record<string, string[]>; onSelect: (id: number) => void; chartData: { date: string; value: number }[]; metrics: AnyRecord | null; equity: AnyRecord[] }) {
  const message = status === 'failed' ? 'This run failed. Check the error message above and adjust the strategy or date range.' : status === 'running' ? 'The worker is loading stored prices and running the rebalance strategy.' : status === 'queued' ? 'Waiting for the worker to calculate portfolio returns.' : 'Choose a run to inspect its equity curve and performance metrics.'
  const selections = Object.entries(rebalanceSelections).sort(([a], [b]) => a.localeCompare(b))
  return <><section className="panel results-toolbar"><div><div className="eyebrow">BACKTEST OUTPUT</div><h2>{activeRun ? `Backtest #${activeRun}` : 'Choose a backtest run'}</h2>{activeRun && <p className={`result-state ${status ?? 'queued'}`}><span className="status-dot" />{status ?? 'Loading run status'}</p>}</div><select className="text-input run-picker" value={activeRun ?? ''} onChange={(e) => onSelect(Number(e.target.value))}><option value="" disabled>Select a run</option>{runs.map((run) => <option value={run.id} key={run.id}>#{run.id} · {run.start_date} to {run.end_date} · {run.status}</option>)}</select></section>{metrics && <div className="metric-grid results-metrics"><MetricValue label="TOTAL RETURN" value={fmtPct(metrics.total_return)} tone="positive" /><MetricValue label="CAGR" value={fmtPct(metrics.cagr)} /><MetricValue label="SHARPE RATIO" value={fmtNum(metrics.sharpe)} /><MetricValue label="SORTINO RATIO" value={fmtNum(metrics.sortino)} /><MetricValue label="MAX DRAWDOWN" value={fmtPct(metrics.maximum_drawdown)} tone="negative" /><MetricValue label="TURNOVER" value={fmtNum(metrics.turnover)} /></div>}<section className="panel result-chart-panel"><PanelHeading title="Portfolio value" subtitle={equity.length ? `${equity.length.toLocaleString()} daily observations · fees and slippage included` : 'Daily equity curve and benchmark series'} />{chartData.length ? <ChartView data={chartData} /> : <div className="result-empty"><div className={status === 'running' || status === 'queued' ? 'loader-orbit' : 'result-empty-icon'}>{status === 'running' || status === 'queued' ? <LoaderCircle size={23} /> : <LineChart size={22} />}</div><strong>{status === 'failed' ? 'No result was saved' : status === 'running' || status === 'queued' ? 'Fetching data and running your backtest' : 'Your next insight starts here'}</strong><span>{message}</span></div>}</section>{selections.length > 0 && <section className="panel rebalance-selection-panel"><PanelHeading title="Stocks selected at rebalance" subtitle="Screening results for this run" />{selections.map(([day, symbols]) => <div className="rebalance-selection-row" key={day}><strong>{day}</strong><span>{symbols.length ? symbols.join(', ') : 'No stocks qualified; portfolio stayed in cash.'}</span></div>)}</section>}<div className="bottom-grid"><section className="panel"><PanelHeading title="Run details" subtitle="Persisted execution configuration" />{activeRun && <div className="details-grid"><span>Run ID</span><strong>#{activeRun}</strong><span>Trading days</span><strong>{equity.length}</strong><span>Total trades</span><strong>{metrics?.total_trades ?? '—'}</strong><span>Win rate</span><strong>{fmtPct(metrics?.win_rate)}</strong><span>Profit factor</span><strong>{fmtNum(metrics?.profit_factor)}</strong></div>}</section><section className="method-card"><ShieldCheck size={18} /><strong>Execution assumptions</strong><p>Prices are loaded from PostgreSQL. Orders use the next available session after the rebalance signal; corporate actions are not applied.</p></section></div></>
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
