import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

type Point = { date: string; value: number; benchmarkValue?: number | null; drawdown?: number | null }

export default function EquityChart({ data, mode = 'equity' }: { data: Point[]; mode?: 'equity' | 'drawdown' }) {
  return <div className="chart-area"><ResponsiveContainer width="100%" height="100%"><AreaChart data={data} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
    <defs><linearGradient id="equityGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#57c8bb" stopOpacity={0.22} /><stop offset="100%" stopColor="#57c8bb" stopOpacity={0} /></linearGradient><linearGradient id="drawdownGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#e58b8b" stopOpacity={0.08} /><stop offset="100%" stopColor="#e58b8b" stopOpacity={0.32} /></linearGradient></defs>
    <CartesianGrid stroke="#202a35" vertical={false} />
    <XAxis dataKey="date" tickLine={false} axisLine={false} tick={{ fill: '#6d7a88', fontSize: 10 }} minTickGap={40} />
    <YAxis tickLine={false} axisLine={false} tick={{ fill: '#8492a0', fontSize: 11 }} width={62} tickFormatter={(value) => mode === 'drawdown' ? `${(Number(value) * 100).toFixed(0)}%` : `₹${Math.round(Number(value) / 1000)}k`} />
    <Tooltip contentStyle={{ background: '#111923', border: '1px solid #293544', borderRadius: 8, color: '#e8edf2', fontSize: 12 }} formatter={(value, name) => [mode === 'drawdown' ? `${(Number(value) * 100).toFixed(2)}%` : `₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`, name === 'benchmarkValue' ? 'Benchmark' : name === 'drawdown' ? 'Drawdown' : 'Portfolio']} />
    {mode === 'drawdown' ? <Area type="monotone" dataKey="drawdown" stroke="#e58b8b" strokeWidth={2} fill="url(#drawdownGradient)" connectNulls={false} /> : <><Area type="monotone" dataKey="value" stroke="#57c8bb" strokeWidth={2} fill="url(#equityGradient)" activeDot={{ r: 4, fill: '#57c8bb', stroke: '#0d151e', strokeWidth: 2 }} /><Area type="monotone" dataKey="benchmarkValue" stroke="#9aa9c0" strokeWidth={1.5} fill="none" connectNulls={false} activeDot={false} /></>}
  </AreaChart></ResponsiveContainer></div>
}
