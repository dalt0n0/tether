import {
  Area, AreaChart, Bar, BarChart, CartesianGrid, Cell, Legend, Line, LineChart, Pie, PieChart,
  RadialBar, RadialBarChart, PolarAngleAxis, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";

export const PALETTE = ["#6366f1", "#22c55e", "#f59e0b", "#06b6d4", "#ec4899", "#a855f7", "#ef4444", "#84cc16", "#14b8a6", "#f97316"];

export interface ChartSpec {
  type: "bar" | "hbar" | "line" | "area" | "pie" | "gauge" | "table";
  title: string;
  data: Record<string, any>[];
  x_key?: string;
  y_keys?: string[];
  unit?: string;
  max?: number;
  stacked?: boolean;
}

const tooltipStyle = { background: "#151a26", border: "1px solid #2a3142", borderRadius: 8, color: "#e5e7eb" };

function inferKeys(spec: ChartSpec) {
  const row = spec.data?.[0] || {};
  const keys = Object.keys(row);
  const x = spec.x_key || keys.find((k) => typeof row[k] === "string") || keys[0];
  const ys = spec.y_keys?.length ? spec.y_keys : keys.filter((k) => k !== x && typeof row[k] === "number");
  return { x, ys };
}

function gaugeColor(pct: number) {
  return pct >= 90 ? "#ef4444" : pct >= 75 ? "#f59e0b" : "#22c55e";
}

export default function Chart({ spec, height = 280 }: { spec: ChartSpec; height?: number }) {
  if (!spec?.data?.length) return <div className="muted small">No data for chart “{spec?.title}”.</div>;
  const { x, ys } = inferKeys(spec);
  const unit = spec.unit || "";
  const fmt = (v: any) => (typeof v === "number" ? `${Math.round(v * 100) / 100}${unit}` : v);

  let body: React.ReactNode;
  if (spec.type === "table") {
    const cols = Array.from(new Set(spec.data.flatMap((r) => Object.keys(r))));
    body = (
      <div className="table-wrap">
        <table className="table">
          <thead>
            <tr>{cols.map((c) => <th key={c}>{c}</th>)}</tr>
          </thead>
          <tbody>
            {spec.data.map((r, i) => (
              <tr key={i}>{cols.map((c) => <td key={c}>{String(r[c] ?? "")}</td>)}</tr>
            ))}
          </tbody>
        </table>
      </div>
    );
  } else if (spec.type === "gauge") {
    body = (
      <div className="gauges">
        {spec.data.map((d, i) => {
          const name = d.name ?? d[x] ?? `#${i + 1}`;
          const value = Number(d.value ?? d[ys[0]] ?? 0);
          const max = Number(d.max ?? spec.max ?? 100);
          const pct = max ? (value / max) * 100 : 0;
          return (
            <div className="gauge" key={i}>
              <ResponsiveContainer width="100%" height={150}>
                <RadialBarChart innerRadius="72%" outerRadius="100%" startAngle={210} endAngle={-30} data={[{ v: pct }]}>
                  <PolarAngleAxis type="number" domain={[0, 100]} tick={false} />
                  <RadialBar dataKey="v" cornerRadius={8} background={{ fill: "#232a3a" }} fill={gaugeColor(pct)} />
                </RadialBarChart>
              </ResponsiveContainer>
              <div className="gauge-val">{fmt(value)}</div>
              <div className="gauge-name">{name}</div>
            </div>
          );
        })}
      </div>
    );
  } else if (spec.type === "pie") {
    body = (
      <ResponsiveContainer width="100%" height={height}>
        <PieChart>
          <Pie data={spec.data} dataKey={ys[0]} nameKey={x} innerRadius="45%" outerRadius="80%" paddingAngle={2}>
            {spec.data.map((_, i) => <Cell key={i} fill={PALETTE[i % PALETTE.length]} stroke="none" />)}
          </Pie>
          <Tooltip contentStyle={tooltipStyle} formatter={fmt} />
          <Legend />
        </PieChart>
      </ResponsiveContainer>
    );
  } else {
    const horizontal = spec.type === "hbar" || (spec.type === "bar" && spec.data.length > 8);
    const common = { data: spec.data, margin: { top: 8, right: 16, left: 4, bottom: 4 } };
    const grid = <CartesianGrid stroke="#232a3a" vertical={false} />;
    const tip = <Tooltip contentStyle={tooltipStyle} formatter={fmt} cursor={{ fill: "#ffffff08" }} />;
    const legend = ys.length > 1 ? <Legend /> : null;
    if (spec.type === "line") {
      body = (
        <ResponsiveContainer width="100%" height={height}>
          <LineChart {...common}>
            {grid}
            <XAxis dataKey={x} stroke="#8b93a7" fontSize={12} />
            <YAxis stroke="#8b93a7" fontSize={12} tickFormatter={fmt} />
            {tip}
            {legend}
            {ys.map((k, i) => <Line key={k} type="monotone" dataKey={k} stroke={PALETTE[i % PALETTE.length]} strokeWidth={2} dot={false} />)}
          </LineChart>
        </ResponsiveContainer>
      );
    } else if (spec.type === "area") {
      body = (
        <ResponsiveContainer width="100%" height={height}>
          <AreaChart {...common}>
            {grid}
            <XAxis dataKey={x} stroke="#8b93a7" fontSize={12} />
            <YAxis stroke="#8b93a7" fontSize={12} tickFormatter={fmt} />
            {tip}
            {legend}
            {ys.map((k, i) => (
              <Area key={k} type="monotone" dataKey={k} stackId={spec.stacked ? "s" : undefined}
                stroke={PALETTE[i % PALETTE.length]} fill={PALETTE[i % PALETTE.length]} fillOpacity={0.25} />
            ))}
          </AreaChart>
        </ResponsiveContainer>
      );
    } else {
      const h = horizontal ? Math.max(height, spec.data.length * 30 + 40) : height;
      body = (
        <ResponsiveContainer width="100%" height={h}>
          <BarChart {...common} layout={horizontal ? "vertical" : "horizontal"}>
            {grid}
            {horizontal ? (
              <>
                <XAxis type="number" stroke="#8b93a7" fontSize={12} tickFormatter={fmt} />
                <YAxis type="category" dataKey={x} stroke="#8b93a7" fontSize={12} width={150} />
              </>
            ) : (
              <>
                <XAxis dataKey={x} stroke="#8b93a7" fontSize={12} />
                <YAxis stroke="#8b93a7" fontSize={12} tickFormatter={fmt} />
              </>
            )}
            {tip}
            {legend}
            {ys.map((k, i) => (
              <Bar key={k} dataKey={k} stackId={spec.stacked ? "s" : undefined} fill={PALETTE[i % PALETTE.length]}
                radius={horizontal ? [0, 4, 4, 0] : [4, 4, 0, 0]} maxBarSize={42} />
            ))}
          </BarChart>
        </ResponsiveContainer>
      );
    }
  }
  return (
    <div className="chart-card">
      <div className="chart-title">{spec.title}</div>
      {body}
    </div>
  );
}
