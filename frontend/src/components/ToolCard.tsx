import { useState } from "react";
import Chart from "./Chart";
import { Elapsed } from "./Dock";
import Icon from "./Icon";

export interface ToolItem {
  kind: "tool";
  id: string;
  name: string;
  input: any;
  result?: string;
  is_error?: boolean;
  meta?: any;
  status?: "next" | "running" | "awaiting" | "done"; // next: lined up behind the step that is running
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

export interface PreviewState {
  loading?: boolean;
  command?: string;
  error?: string;
  results?: { host: string; available: boolean; reasons: string[]; output: string; ok?: boolean }[];
}

function PreviewPanel({ p, edited }: { p: PreviewState; edited: boolean }) {
  if (p.loading) return <div className="preview loading"><span className="spin" /> Previewing with -WhatIf…</div>;
  if (p.error) return <div className="preview"><div className="error small">{p.error}</div></div>;
  const results = p.results || [];
  return (
    <div className="preview">
      <div className="preview-head">
        <Icon name="eye" size={14} /> Preview{edited ? " of the edited command" : ""}
        <span className="muted small"> · run with -WhatIf in a fresh PowerShell on each server; nothing was changed</span>
      </div>
      {results.map((r) => (
        <div key={r.host} className="preview-host">
          {results.length > 1 && <div className="preview-name">{r.host}</div>}
          {r.available ? <pre className="output">{r.output}</pre> : (
            <div className="preview-none">
              <span>No preview for this command:</span>
              <ul>{r.reasons.map((x) => <li key={x}>{x}</li>)}</ul>
            </div>
          )}
        </div>
      ))}
      <div className="hint">Variables and modules from earlier steps aren't loaded in the preview, so commands that rely on them may show errors here that the real run won't.</div>
    </div>
  );
}

const LABEL: Record<string, string> = {
  remote_powershell: "PowerShell",
  list_hosts: "List servers",
  render_chart: "Chart",
  fetch_url: "Fetch page",
  update_plan: "Plan",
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
  if (t.status === "next" || m.skipped || m.stopped) return { node: "note", step: "" };
  if (t.result === undefined) return { node: "running", step: "lit" };
  if (t.is_error) return { node: "fault", step: denied ? "" : "fault-step" };
  if (t.name.startsWith("mcp__") || t.name === "web_search" || t.name === "fetch_url") return { node: "ext", step: "" };
  if (t.name === "render_chart") return { node: "text", step: "" };
  return { node: m.risk === "write" ? "write" : "read", step: "" };
}

export function ApprovalCard({ a, onDecide, more = 0, preview, onPreview }: {
  a: Approval; onDecide: (d: any) => void; more?: number;
  preview?: PreviewState; onPreview?: (command: string | undefined) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [cmd, setCmd] = useState(a.command);
  const [note, setNote] = useState("");
  const isShell = a.tool === "remote_powershell";
  const several = isShell && a.target.includes(", ");
  const edited = editing && cmd !== a.command;
  return (
    <div className="approval">
      <div className="approval-head">
        <span className="t">{a.critical ? "Protected command: your approval is required" : "Waiting for your approval"}</span>
        <span className="muted">{toolLabel(a.tool)}{a.target ? ` on ${a.target}` : ""}</span>
        {several && <span className="pill">{a.target.split(", ").length} servers</span>}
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
      {preview && <PreviewPanel p={preview} edited={!!preview.command && preview.command !== a.command} />}
      <div className="row gap wrap">
        <button className="btn approve" onClick={() => onDecide({ decision: "approve", edited_command: editing && cmd !== a.command ? cmd : undefined })}>
          {editing ? "Run edited command" : "Approve and run"}
        </button>
        {isShell && (
          <button className="btn" onClick={() => setEditing(!editing)}>
            {editing ? "Cancel edit" : "Edit first"}
          </button>
        )}
        {isShell && onPreview && (
          <button className="btn" disabled={preview?.loading} onClick={() => onPreview(edited ? cmd : undefined)}
            title="Run this with -WhatIf first: see what it would change, without changing anything">
            <Icon name="eye" size={14} /> {preview?.results || preview?.error ? "Preview again" : "Preview"}
          </button>
        )}
        {a.can_always && (
          <button className="btn" onClick={() => onDecide({ decision: "always" })}>
            Allow every {isShell ? (several ? "command on these servers" : `command on ${a.target}`) : "call"} in this chat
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
    </div>
  );
}

export default function ToolCard({ t, since, onStop }: { t: ToolItem; since?: number; onStop?: () => void }) {
  const [open, setOpen] = useState(false);
  const [stopping, setStopping] = useState(false);
  if (t.name === "render_chart") return <Chart spec={t.input} />;
  const m = t.meta || {};
  const isShell = t.name === "remote_powershell";
  const target = m.target || t.input?.host || (Array.isArray(t.input?.hosts) ? t.input.hosts.join(", ") : undefined);
  const command = m.command || t.input?.command; // an edited command is what ran
  const line = isShell ? command : t.name === "web_search" ? t.input?.query : t.name === "fetch_url" ? t.input?.url : JSON.stringify(t.input || {});
  const state =
    t.status === "awaiting" ? <span className="warn">waiting for approval</span>
    : t.status === "next" ? <span>up next</span>
    : t.result === undefined ? <span className="ok">{stopping ? "stopping" : "running"} {since && <Elapsed since={since} />}</span>
    : m.skipped ? <span>{m.decision === "skipped" ? "not run: you sent a message first" : "not run"}</span>
    : m.stopped ? <span className="warn">you stopped this</span>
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
      {onStop && <button className="btn small tool-stop" disabled={stopping} title="Stop only this command. The agent carries on with the rest."
        onClick={() => { setStopping(true); onStop(); }}><Icon name="stop" size={13} /> Stop this command</button>}
      {open && (
        <div className="tool-body">
          {isShell && t.input?.purpose && <div className="small muted">{t.input.purpose}</div>}
          {isShell && m.command && m.command !== t.input?.command && <div className="small muted">Edited before it ran. The agent proposed:</div>}
          {isShell && m.command && m.command !== t.input?.command && <pre className="code">{t.input?.command}</pre>}
          {isShell && m.command && m.command !== t.input?.command && <div className="small muted">What ran:</div>}
          {isShell ? <pre className="code">{command}</pre> : <pre className="code">{JSON.stringify(t.input, null, 2)}</pre>}
          {m.shortened && <div className="small muted">Long output: the agent got only its start and end.</div>}
          {t.result !== undefined && <pre className={"output" + (t.is_error ? " err" : "")}>{t.result || "(no output)"}</pre>}
        </div>
      )}
    </div>
  );
}
