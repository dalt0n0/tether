import { Fragment, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, fmtTime } from "../api";

export default function Audit() {
  const [rows, setRows] = useState<any[]>([]);
  const [f, setF] = useState({ q: "", host: "", decision: "" });
  const [open, setOpen] = useState<number | null>(null);
  const load = () => {
    const p = new URLSearchParams(Object.entries(f).filter(([, v]) => v) as any);
    api(`/api/audit?${p}`).then(setRows);
  };
  useEffect(() => { load(); }, []);

  const exportCsv = () => {
    const cols = ["ts", "username", "host", "tool", "risk", "decision", "ok", "duration_ms", "command"];
    // Commands and usernames come from the agent or from whoever tried to sign in. A cell starting with
    // = + - @ (or a tab / carriage return before one) runs as a formula in Excel, so prefix it with '.
    const esc = (v: any) => {
      let s = String(v ?? "");
      if (/^[=+\-@\t\r]/.test(s)) s = "'" + s;
      return `"${s.replace(/"/g, '""')}"`;
    };
    const csv = [cols.join(","), ...rows.map((r) => cols.map((c) => esc(c === "ts" ? new Date(r.ts * 1000).toISOString() : r[c])).join(","))].join("\n");
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
    a.download = "tether-audit.csv";
    a.click();
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>Audit log</h1>
        <span className="muted">Every command the agent or a person ran, with who approved it.</span>
      </div>
      <div className="row gap filters">
        <input placeholder="Search command / output" value={f.q} onChange={(e) => setF({ ...f, q: e.target.value })} onKeyDown={(e) => e.key === "Enter" && load()} />
        <input placeholder="Host" value={f.host} onChange={(e) => setF({ ...f, host: e.target.value })} onKeyDown={(e) => e.key === "Enter" && load()} />
        <select value={f.decision} onChange={(e) => setF({ ...f, decision: e.target.value })}>
          <option value="">Any decision</option>
          <option value="auto">Auto</option>
          <option value="approved">Approved</option>
          <option value="denied">Denied</option>
          <option value="user">Typed by user</option>
        </select>
        <button className="btn" onClick={load}>Filter</button>
        <span className="grow" />
        <button className="btn ghost" onClick={exportCsv}>Export CSV</button>
      </div>
      <div className="table-wrap card flush">
        <table className="table">
          <thead>
            <tr><th>Time</th><th>User</th><th>Host</th><th>Tool</th><th>Command</th><th>Risk</th><th>Decision</th><th>Result</th><th>Time</th></tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <Fragment key={r.id}>
                <tr className="clickable" onClick={() => setOpen(open === r.id ? null : r.id)}>
                  <td className="nowrap">{fmtTime(r.ts)}</td>
                  <td>{r.username}</td>
                  <td>{r.host}</td>
                  <td>{r.tool}</td>
                  <td className="cmd-cell"><code>{(r.command || "").slice(0, 140)}</code></td>
                  <td>{r.risk && <span className={"pill " + (r.risk === "write" ? "red" : "green")}>{r.risk}</span>}</td>
                  <td className="small">{r.decision}</td>
                  <td>{r.ok ? <span className="pill green">ok</span> : <span className="pill red">fail</span>}</td>
                  <td className="small nowrap">{r.duration_ms ? `${(r.duration_ms / 1000).toFixed(1)}s` : ""}</td>
                </tr>
                {open === r.id && (
                  <tr>
                    <td colSpan={9}>
                      <pre className="code">{r.command}</pre>
                      <pre className="output">{r.output}</pre>
                      {r.conversation_id && <Link to={`/chat/${r.conversation_id}`}>Open conversation</Link>}
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
        {!rows.length && <div className="muted pad">No entries.</div>}
      </div>
    </div>
  );
}
