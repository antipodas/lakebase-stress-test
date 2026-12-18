// Recharts wrappers styled to the editorial theme. Theme-aware colors read
// from CSS variables at render time.
import { type ReactNode, useMemo } from 'react';
import {
  ResponsiveContainer,
  LineChart,
  Line,
  AreaChart,
  Area,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
  type TooltipProps,
} from 'recharts';

function cssVar(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback;
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return v || fallback;
}

export function useChartColors() {
  // Recomputed each render so theme changes reflect.
  return useMemo(
    () => ({
      series: [
        cssVar('--chart-1', '#b22222'),
        cssVar('--chart-2', '#3a5a78'),
        cssVar('--chart-3', '#b7791f'),
        cssVar('--chart-4', '#3f7a4b'),
        cssVar('--chart-5', '#7d5a9c'),
        cssVar('--chart-6', '#9c6b3f'),
      ],
      grid: cssVar('--chart-grid', '#e4dfd7'),
      axis: cssVar('--chart-axis', '#8b857a'),
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    []
  );
}

interface SeriesDef {
  key: string;
  label: string;
  color?: string;
}

interface Annotation {
  x: string | number;
  label: string;
}

function ThemedTooltip({ active, payload, label, unit }: TooltipProps<number, string> & { unit?: string }) {
  if (!active || !payload || !payload.length) return null;
  return (
    <div className="chart-tooltip">
      <div className="tt-label">{String(label)}</div>
      {payload.map((p, i) => (
        <div className="tt-row" key={i}>
          <span className="tt-dot" style={{ background: p.color }} />
          <span>{p.name}</span>
          <strong style={{ marginLeft: 'auto', color: 'var(--text)' }}>
            {typeof p.value === 'number' ? p.value.toLocaleString() : p.value}
            {unit ? ` ${unit}` : ''}
          </strong>
        </div>
      ))}
    </div>
  );
}

const AXIS_STYLE = { fontSize: 11 };

export function LineChartCard({
  data,
  xKey,
  series,
  height = 240,
  unit,
  annotations,
  yLabel,
}: {
  data: Record<string, unknown>[];
  xKey: string;
  series: SeriesDef[];
  height?: number;
  unit?: string;
  annotations?: Annotation[];
  yLabel?: string;
}) {
  const c = useChartColors();
  return (
    <div style={{ width: '100%', height }}>
      <ResponsiveContainer>
        <LineChart data={data} margin={{ top: 8, right: 14, bottom: 4, left: yLabel ? 6 : -8 }}>
          <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={xKey} stroke={c.axis} tick={AXIS_STYLE} tickLine={false} axisLine={{ stroke: c.grid }} minTickGap={28} />
          <YAxis stroke={c.axis} tick={AXIS_STYLE} tickLine={false} axisLine={false} width={yLabel ? 52 : 44}
            label={yLabel ? { value: yLabel, angle: -90, position: 'insideLeft', fill: c.axis, fontSize: 11, dy: 30 } : undefined} />
          <Tooltip content={<ThemedTooltip unit={unit} />} />
          {annotations?.map((a, i) => (
            <ReferenceLine key={i} x={a.x} stroke={c.axis} strokeDasharray="4 3" label={{ value: a.label, position: 'top', fill: c.axis, fontSize: 10 }} />
          ))}
          {series.map((s, i) => (
            <Line
              key={s.key}
              type="monotone"
              dataKey={s.key}
              name={s.label}
              stroke={s.color ?? c.series[i % c.series.length]}
              strokeWidth={2}
              dot={false}
              activeDot={{ r: 3.5 }}
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}

export function AreaChartCard({
  data,
  xKey,
  series,
  height = 240,
  unit,
}: {
  data: Record<string, unknown>[];
  xKey: string;
  series: SeriesDef[];
  height?: number;
  unit?: string;
}) {
  const c = useChartColors();
  return (
    <div style={{ width: '100%', height }}>
      <ResponsiveContainer>
        <AreaChart data={data} margin={{ top: 8, right: 14, bottom: 4, left: -8 }}>
          <defs>
            {series.map((s, i) => {
              const col = s.color ?? c.series[i % c.series.length];
              return (
                <linearGradient key={s.key} id={`grad-${s.key}`} x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor={col} stopOpacity={0.28} />
                  <stop offset="100%" stopColor={col} stopOpacity={0.02} />
                </linearGradient>
              );
            })}
          </defs>
          <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={xKey} stroke={c.axis} tick={AXIS_STYLE} tickLine={false} axisLine={{ stroke: c.grid }} minTickGap={28} />
          <YAxis stroke={c.axis} tick={AXIS_STYLE} tickLine={false} axisLine={false} width={44} />
          <Tooltip content={<ThemedTooltip unit={unit} />} />
          {series.map((s, i) => {
            const col = s.color ?? c.series[i % c.series.length];
            return (
              <Area key={s.key} type="monotone" dataKey={s.key} name={s.label} stroke={col} strokeWidth={2} fill={`url(#grad-${s.key})`} isAnimationActive={false} />
            );
          })}
        </AreaChart>
      </ResponsiveContainer>
    </div>
  );
}

export function BarChartCard({
  data,
  xKey,
  series,
  height = 240,
  unit,
}: {
  data: Record<string, unknown>[];
  xKey: string;
  series: SeriesDef[];
  height?: number;
  unit?: string;
}) {
  const c = useChartColors();
  return (
    <div style={{ width: '100%', height }}>
      <ResponsiveContainer>
        <BarChart data={data} margin={{ top: 8, right: 14, bottom: 4, left: -8 }}>
          <CartesianGrid stroke={c.grid} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey={xKey} stroke={c.axis} tick={AXIS_STYLE} tickLine={false} axisLine={{ stroke: c.grid }} minTickGap={16} />
          <YAxis stroke={c.axis} tick={AXIS_STYLE} tickLine={false} axisLine={false} width={44} />
          <Tooltip content={<ThemedTooltip unit={unit} />} cursor={{ fill: 'var(--surface-2)' }} />
          {series.map((s, i) => (
            <Bar key={s.key} dataKey={s.key} name={s.label} fill={s.color ?? c.series[i % c.series.length]} radius={[3, 3, 0, 0]} isAnimationActive={false} />
          ))}
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}

export function ChartLegend({ series }: { series: (SeriesDef & { resolvedColor?: string })[] }) {
  const c = useChartColors();
  return (
    <div className="legend" style={{ marginTop: 10 }}>
      {series.map((s, i) => (
        <span className="legend-item" key={s.key}>
          <span className="legend-swatch" style={{ background: s.color ?? s.resolvedColor ?? c.series[i % c.series.length] }} />
          {s.label}
        </span>
      ))}
    </div>
  );
}

export function ChartFrame({ title, source, children, action }: { title: ReactNode; source?: ReactNode; children: ReactNode; action?: ReactNode }) {
  return (
    <div className="card">
      <div className="card-header">
        <div className="hstack" style={{ gap: 8 }}>
          <h3>{title}</h3>
          {source}
        </div>
        {action}
      </div>
      <div className="card-body">{children}</div>
    </div>
  );
}
