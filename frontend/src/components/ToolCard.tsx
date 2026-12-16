import { useState } from "react";
import Chart from "./Chart";
import Icon from "./Icon";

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
  remote_powershell: "PowerShell",
  list_hosts: "List servers",
  render_chart: "Chart",
  fetch_url: "Fetch page",
  web_search: "Web search",
};

export function toolLabel(name: string) {
  if (LABEL[name]) return LABEL[name];
  const m = name.match(/^mcp__(.+?)__(.+)$/);
  return m ? `${m[1]} · ${m[2]}` : name;
}

/** Which node a step gets on the line: read (circle), change (square), outside tool (diamond). */
export function nodeFor(t: ToolItem): { node: string; step: string } {
  const m = t.meta || {};
  const denied = t.is_error && (m.decision === "denied" || String(m.decision || "").startsWith("denied") || String(m.decision || "").startsWith("read-only"));
  if (t.status === "awaiting") return { node: "wait", step: "open" };
  if (t.result === undefined) return { node: "running", step: "lit" };
  if (t.is_error) return { node: "fault", step: denied ? "" : "fault-step" };
  if (t.name.startsWith("mcp__") || t.name === "web_search" || t.name === "fetch_url") return { node: "ext", step: "" };
  if (t.name === "render_chart") return { node: "text", step: "" };
  return { node: m.risk === "write" ? "write" : "read", step: "" };
}

export function ApprovalCard({ a, onDecide, more = 0 }: { a: Approval; onDecide: (d: any) => void; more?: number }) {
  const [editing, setEditing] = useState(false);
  const [cmd, setCmd] = useState(a.command);
  const [note, setNote] = useState("");
  const isShell = a.tool === "remote_powershell";
  return (
    <div className="approval">
      <div className="approval-head">
        <span className="t">{a.critical ? "Protected command: your approval is required" : "Waiting for your approval"}</span>
        <span className="muted">{toolLabel(a.tool)}{a.target ? ` on ${a.target}` : ""}</span>
        {isShell && <span className={"pill " + (a.risk === "write" ? "warn" : "green")}>{a.risk === "write" ? "may change state" : "read-only"}</span>}
        {more > 0 && <span className="queue">+{more} more waiting</span>}
      </div>
      {a.input?.purpose && <div className="purpose">{a.input.purpose}</div>}
      {a.critical && (
        <div className="critical-note">
          <Icon name="warn" size={15} />
          {a.critical === "internal-url" ? (
            <span>Fetches an address inside your network, from Tether itself. It always needs approval, even in Auto mode.</span>
          ) : (
            <span>Matches the protected pattern <code>{a.critical}</code>. It always needs approval, even in Auto mode.</span>
          )}
        </div>
      )}
      {editing ? (
        <textarea className="code-edit" value={cmd} onChange={(e) => setCmd(e.target.value)} rows={Math.min(14, cmd.split("\n").length + 1)} autoFocus />
      ) : (
        <pre className="code">{a.command}</pre>
      )}
      <div className="why">Why it needs approval: {a.reason}</div>
      <div className="row gap wrap">
        <button className="btn approve" onClick={() => onDecide({ decision: "approve", edited_command: editing && cmd !== a.command ? cmd : undefined })}>
          {editing ? "Run edited command" : "Approve and run"}
        </button>
        {isShell && (
          <button className="btn" onClick={() => setEditing(!editing)}>
            {editing ? "Cancel edit" : "Edit first"}
          </button>
        )}
        {a.can_always && (
          <button className="btn" onClick={() => onDecide({ decision: "always" })}>
            Allow every {isShell ? `command on ${a.target}` : "call"} in this chat
          </button>
        )}
        <span className="grow" />
        <div className="deny-row">
          <input className="note" placeholder="Note to the agent (sent with a denial)" value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="btn danger" onClick={() => onDecide({ decision: "deny", feedback: note || undefined })}>
            Deny
          </button>
        </div>
      </div>
      <div className="hint">The message box comes back once this is decided.</div>
    </div>
  );
}

export default function ToolCard({ t }: { t: ToolItem }) {
  const [open, setOpen] = useState(false);
  if (t.name === "render_chart") return <Chart spec={t.input} />;
  const m = t.meta || {};
  const isShell = t.name === "remote_powershell";
  const target = m.target || t.input?.host;
  const line = isShell ? t.input?.command : t.name === "web_search" ? t.input?.query : t.name === "fetch_url" ? t.input?.url : JSON.stringify(t.input || {});
  const state =
    t.status === "awaiting" ? <span className="warn">waiting for approval</span>
    : t.result === undefined ? <span className="ok">running</span>
    : t.is_error ? <span className="danger-text">{m.decision && !/^approved|^auto/.test(m.decision) ? m.decision : "failed"}</span>
    : m.decision && m.decision !== "auto (read-only)" && m.decision !== "auto" ? <span>{m.decision}</span> : null;
  return (
    <div className={"tool" + (open ? " open" : "")}>
      <div className="who">{toolLabel(t.name)}{target && <span className="tgt">{target}</span>}</div>
      <div className="tool-head" onClick={() => setOpen(!open)} role="button" tabIndex={0} aria-expanded={open}
        onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), setOpen(!open))}>
        <Icon name="chevron" size={13} className="chev" />
        <span className={"tool-cmd" + (line === "{}" ? " none" : "")} title={isShell ? t.input?.purpose : undefined}>{line === "{}" ? "no arguments" : line}</span>
        <span className="tool-meta">
          {state}
          {m.duration_ms !== undefined && <span>{(m.duration_ms / 1000).toFixed(1)} s</span>}
        </span>
      </div>
      {open && (
        <div className="tool-body">
          {isShell && t.input?.purpose && <div className="small muted">{t.input.purpose}</div>}
          {isShell ? <pre className="code">{t.input?.command}</pre> : <pre className="code">{JSON.stringify(t.input, null, 2)}</pre>}
          {t.result !== undefined && <pre className={"output" + (t.is_error ? " err" : "")}>{t.result || "(no output)"}</pre>}
        </div>
      )}
    </div>
  );
}
