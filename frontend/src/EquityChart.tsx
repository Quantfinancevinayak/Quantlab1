import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

type Point = { date: string; value: number }

export default function EquityChart({ data }: { data: Point[] }) {
  return <div className="chart-area"><ResponsiveContainer width="100%" height="100%"><AreaChart data={data} margin={{ top: 12, right: 10, left: 0, bottom: 0 }}>
    <defs><linearGradient id="equityGradient" x1="0" y1="0" x2="0" y2="1"><stop offset="0%" stopColor="#57c8bb" stopOpacity={0.22} /><stop offset="100%" stopColor="#57c8bb" stopOpacity={0} /></linearGradient></defs>
    <CartesianGrid stroke="#202a35" vertical={false} />
    <XAxis dataKey="date" tickLine={false} axisLine={false} tick={{ fill: '#6d7a88', fontSize: 10 }} minTickGap={40} />
    <YAxis tickLine={false} axisLine={false} tick={{ fill: '#6d7a88', fontSize: 10 }} width={58} tickFormatter={(value) => `₹${Math.round(value / 1000)}k`} />
    <Tooltip contentStyle={{ background: '#111923', border: '1px solid #293544', borderRadius: 8, color: '#e8edf2', fontSize: 12 }} formatter={(value) => [`₹${Number(value).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`, 'Portfolio']} />
    <Area type="monotone" dataKey="value" stroke="#57c8bb" strokeWidth={2} fill="url(#equityGradient)" activeDot={{ r: 4, fill: '#57c8bb', stroke: '#0d151e', strokeWidth: 2 }} />
  </AreaChart></ResponsiveContainer></div>
}
