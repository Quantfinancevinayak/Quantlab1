import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

type FanPoint = { day: number; p5: number; p25: number; p50: number; p75: number; p95: number }

export default function MonteCarloChart({ data }: { data: FanPoint[] }) {
  return <div className="chart-area monte-carlo-chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{ top: 12, right: 16, left: 8, bottom: 4 }}>
    <CartesianGrid stroke="#263543" vertical={false} />
    <XAxis dataKey="day" tickLine={false} axisLine={false} tick={{ fill: '#a4b1bc', fontSize: 12 }} tickFormatter={(day) => `${day}d`} minTickGap={48} />
    <YAxis tickLine={false} axisLine={false} tick={{ fill: '#a4b1bc', fontSize: 12 }} width={94} tickFormatter={(value) => `₹${Number(value).toLocaleString('en-IN', { notation: 'compact', maximumFractionDigits: 1 })}`} />
    <Tooltip contentStyle={{ background: '#101a24', border: '1px solid #354653', borderRadius: 8, color: '#f0f5f8', fontSize: 13 }} labelFormatter={(day) => `Trading day ${day}`} formatter={(value, name) => [`₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`, `Portfolio ${String(name).toUpperCase()}`]} />
    <Line dataKey="p5" stroke="#d88d91" strokeWidth={1.5} dot={false} isAnimationActive={false} />
    <Line dataKey="p25" stroke="#dbb76a" strokeWidth={1.5} dot={false} isAnimationActive={false} />
    <Line dataKey="p50" stroke="#6ed8c3" strokeWidth={2.5} dot={false} isAnimationActive={false} />
    <Line dataKey="p75" stroke="#8fb8db" strokeWidth={1.5} dot={false} isAnimationActive={false} />
    <Line dataKey="p95" stroke="#b49ae0" strokeWidth={1.5} dot={false} isAnimationActive={false} />
  </LineChart></ResponsiveContainer></div>
}
