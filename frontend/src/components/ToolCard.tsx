import { useState } from "react";
import Chart from "./Chart";

export interface ToolItem {
  kind: "tool";
  id: string;
  name: string;
  input: any;
  result?: string;
  is_error?: boolean;
  meta?: any;
  status?: "running" | "awaiting" | "done";
}

export interface Approval {
  approval_id: string;
  tool_use_id: string;
  tool: string;
  input: any;
  risk: string;
  reason: string;
  target: string;
  command: string;
  critical: string | null;
  can_always: boolean;
}

const LABEL: Record<string, string> = {
  remote_powershell: "Remote shell",
  list_hosts: "List hosts",
  render_chart: "Chart",
  fetch_url: "Fetch URL",
  web_search: "Web search",
};

function toolLabel(name: string) {
  if (LABEL[name]) return LABEL[name];
  const m = name.match(/^mcp__(.+?)__(.+)$/);
  return m ? `${m[1]} · ${m[2]}` : name;
}

export function ApprovalCard({ a, onDecide }: { a: Approval; onDecide: (d: any) => void }) {
  const [editing, setEditing] = useState(false);
  const [cmd, setCmd] = useState(a.command);
  const [note, setNote] = useState("");
  const isShell = a.tool === "remote_powershell";
  return (
    <div className={"approval" + (a.critical ? " critical" : "")}>
      <div className="approval-head">
        <span className="pill warn">Needs approval</span>
        <b>{toolLabel(a.tool)}</b>
        {a.target && <span className="muted">on {a.target}</span>}
        <span className={"pill " + (a.risk === "write" ? "red" : "green")}>{a.risk === "write" ? "may change state" : "read-only"}</span>
      </div>
      {a.input?.purpose && <div className="purpose">{a.input.purpose}</div>}
      {a.critical && (
        <div className="critical-note">
          ⚠ This matches a protected pattern (<code>{a.critical}</code>). It always needs approval, even in auto mode.
        </div>
      )}
      {editing ? (
        <textarea className="code-edit" value={cmd} onChange={(e) => setCmd(e.target.value)} rows={Math.min(14, cmd.split("\n").length + 1)} />
      ) : (
        <pre className="code">{a.command}</pre>
      )}
      <div className="muted small">Why flagged: {a.reason}</div>
      <input className="note" placeholder="Optional note to the agent (sent with a denial)" value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="row gap">
        <button className="btn primary" onClick={() => onDecide({ decision: "approve", edited_command: editing && cmd !== a.command ? cmd : undefined })}>
          {editing ? "Run edited" : "Approve"}
        </button>
        {a.can_always && (
          <button className="btn" onClick={() => onDecide({ decision: "always" })}>
            Allow all {isShell ? `on ${a.target}` : "calls"} this chat
          </button>
        )}
        {isShell && (
          <button className="btn ghost" onClick={() => setEditing(!editing)}>
            {editing ? "Cancel edit" : "Edit"}
          </button>
        )}
        <span className="grow" />
        <button className="btn danger" onClick={() => onDecide({ decision: "deny", feedback: note || undefined })}>
          Deny
        </button>
      </div>
    </div>
  );
}

export default function ToolCard({ t }: { t: ToolItem }) {
  const [open, setOpen] = useState(false);
  if (t.name === "render_chart") {
    return <Chart spec={t.input} />;
  }
  const m = t.meta || {};
  const isShell = t.name === "remote_powershell";
  const status =
    t.status === "awaiting" ? <span className="pill warn">awaiting approval</span>
    : t.result === undefined ? <span className="pill blue pulse">running</span>
    : t.is_error ? <span className="pill red">{m.decision === "denied" || String(m.decision || "").startsWith("read-only") ? "denied" : "error"}</span>
    : <span className="pill green">ok</span>;
  const summary = isShell ? t.input?.purpose || t.input?.command : t.name === "web_search" ? t.input?.query : t.name === "fetch_url" ? t.input?.url : "";
  return (
    <div className={"tool" + (open ? " open" : "")}>
      <div className="tool-head" onClick={() => setOpen(!open)}>
        <span className="chev">{open ? "▾" : "▸"}</span>
        <b>{toolLabel(t.name)}</b>
        {(m.target || t.input?.host) && <span className="muted">· {m.target || t.input?.host}</span>}
        <span className="tool-sum">{summary}</span>
        {m.decision && <span className="muted small">{m.decision}</span>}
        {m.duration_ms !== undefined && <span className="muted small">{(m.duration_ms / 1000).toFixed(1)}s</span>}
        {status}
      </div>
      {open && (
        <div className="tool-body">
          {isShell ? <pre className="code">{t.input?.command}</pre> : <pre className="code">{JSON.stringify(t.input, null, 2)}</pre>}
          {t.result !== undefined && <pre className={"output" + (t.is_error ? " err" : "")}>{t.result}</pre>}
        </div>
      )}
    </div>
  );
}
