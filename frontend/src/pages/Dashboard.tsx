import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtTime } from "../api";
import Chart from "../components/Chart";

export default function Dashboard() {
  const [days, setDays] = useState(30);
  const [s, setS] = useState<any>(null);
  const [sessions, setSessions] = useState<any[]>([]);
  useEffect(() => {
    api(`/api/stats?days=${days}`).then(setS);
    api("/api/sessions").then(setSessions);
    const t = setInterval(() => api("/api/sessions").then(setSessions), 10000);
    return () => clearInterval(t);
  }, [days]);
  if (!s) return <div className="page muted">Loading…</div>;
  const T = s.totals;
  const byDay = (rows: any[]) => rows.map((r) => { // "2026-12-16" to "Dec 16", without a time zone shifting the day
    const [y, m, d] = String(r.day).split("-").map(Number);
    return { ...r, day: new Date(y, m - 1, d).toLocaleDateString(undefined, { month: "short", day: "numeric" }) };
  });
  const RED = "#e5534b", TEAL = "#4fb8a0";
  const tiles = [
    ["Servers", T.hosts], ["Open sessions", T.active_sessions], ["Conversations", T.conversations],
    ["Commands run", T.commands], ["Tokens", T.tokens.toLocaleString()], ["MCP tools", T.mcp_tools],
  ];
  return (
    <div className="page">
      <div className="page-head">
        <h1>Dashboard</h1>
        <span className="grow" />
        <div className="seg">
          {[7, 30, 90].map((d) => <button key={d} className={d === days ? "on" : ""} onClick={() => setDays(d)}>{d} days</button>)}
        </div>
      </div>
      <div className="title-block">
        {tiles.map(([k, v]) => (
          <div key={k} className="f"><div className="label">{k}</div><div className="v">{v}</div></div>
        ))}
      </div>
      <div className="dash-grid">
        <Chart spec={{ type: "area", title: "Tokens per day", data: byDay(s.tokens_by_day), x_key: "day", y_keys: ["input", "output"], stacked: true }} />
        <Chart spec={{ type: "bar", title: "Commands per day", data: byDay(s.commands_by_day), x_key: "day", y_keys: ["ok", "failed"], stacked: true }} columns colors={{ ok: TEAL, failed: RED }} />
        <Chart spec={{ type: "pie", title: "Tokens by model", data: s.tokens_by_model, x_key: "model", y_keys: ["tokens"] }} />
        <Chart spec={{ type: "hbar", title: "Commands by server", data: s.commands_by_host, x_key: "host", y_keys: ["commands"] }} />
        <Chart spec={{ type: "pie", title: "Approval decisions", data: s.decisions, x_key: "decision", y_keys: ["count"] }} />
        <div className="chart-card">
          <div className="chart-title">Live sessions</div>
          {!sessions.length && <div className="muted small">No open remote sessions.</div>}
          {sessions.map((x) => (
            <div key={x.host_id} className="row gap sess">
              <span className={"seg-line" + (x.busy ? " busy" : "")} style={{ marginRight: 4 }} />
              <b>{x.name}</b>
              <span className="muted small grow">{x.info?.OS}</span>
              <span className="muted small">idle since {fmtTime(x.last_used)}</span>
              <Link className="btn ghost small" to={`/console/${x.host_id}`}>Console</Link>
            </div>
          ))}
        </div>
      </div>
      <div className="chart-card">
        <div className="chart-title">Recent activity</div>
        <table className="table">
          <tbody>
            {s.recent.map((r: any) => (
              <tr key={r.id}>
                <td className="nowrap small">{fmtTime(r.ts)}</td>
                <td>{r.host}</td>
                <td className="cmd-cell"><code>{(r.command || "").slice(0, 120)}</code></td>
                <td className="small">{r.decision}</td>
                <td>{r.ok ? <span className="pill green">ok</span> : <span className="pill red">fail</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {!s.recent.length && <div className="muted small">Nothing yet.</div>}
      </div>
    </div>
  );
}
