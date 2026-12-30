import { useRef, useState } from "react";
import Chart from "./Chart";
import { Elapsed } from "./Dock";
import Icon from "./Icon";
import Menu from "./Menu";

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
  asked?: number;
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

const say = (v: unknown) => {
  const s = v === null || v === undefined ? "" : typeof v === "object" ? JSON.stringify(v) : String(v);
  return s.length > 300 ? s.slice(0, 300) + "…" : s;
};

/** What the agent says a command changes and how to undo it. It comes from the model, so any shape may arrive. */
export function claims(input: any): { changes: { what: string; now: string; after: string }[]; undo: string } {
  const rows = Array.isArray(input?.changes) ? input.changes : [];
  return {
    changes: rows.filter((c: any) => c && typeof c === "object").slice(0, 12)
      .map((c: any) => ({ what: say(c.what), now: say(c.now), after: say(c.after) })).filter((c: any) => c.what || c.after),
    undo: say(input?.undo),
  };
}

function Changes({ rows }: { rows: { what: string; now: string; after: string }[] }) {
  return (
    <table className="changes">
      <thead><tr><th scope="col">Changes</th><th scope="col">Now</th><th scope="col">After</th></tr></thead>
      <tbody>{rows.map((c, i) => <tr key={i}><td>{c.what}</td><td>{c.now || "not checked"}</td><td>{c.after}</td></tr>)}</tbody>
    </table>
  );
}

export function ApprovalCard({ a, onDecide, more = 0, preview, onPreview }: {
  a: Approval; onDecide: (d: any) => void; more?: number;
  preview?: PreviewState; onPreview?: (command: string | undefined) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [cmd, setCmd] = useState(a.command);
  const [denying, setDenying] = useState(false);
  const [note, setNote] = useState("");
  const denyButton = useRef<HTMLButtonElement>(null);
  const isShell = a.tool === "remote_powershell";
  const writes = isShell && a.risk === "write";
  const page = a.tool === "fetch_url"; // reading a web page is not "running" anything
  const several = isShell && a.target.includes(", ");
  const edited = editing && cmd !== a.command;
  const { changes, undo } = claims(a.input);
  const on = a.target && isShell ? ` on ${a.target}` : "";
  const purpose = typeof a.input?.purpose === "string" ? a.input.purpose : "";
  const deny = () => onDecide({ decision: "deny", feedback: note.trim() || undefined });
  return (
    <section className={"approval" + (a.critical ? " critical" : "")} aria-label="Waiting for your approval">
      <div className="approval-head">
        {a.critical === "internal-url" ? "Address inside your network, waiting for you" : a.critical ? `Protected command${on}, waiting for you` : writes ? `Change${on}, waiting for you` : isShell ? `Command${on}, waiting for you` : `${toolLabel(a.tool)}, waiting for you`}
        {more > 0 && <span className="queue">{more} more after this</span>}
      </div>
      <h2>{purpose || (writes ? "The agent gave no reason for this command" : isShell ? "Run this command" : page ? "Open this web address" : `Use ${toolLabel(a.tool)}`)}</h2>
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
      {!edited && changes.length > 0 && <Changes rows={changes} />}
      {!edited && writes && <div className="undo"><b>To undo:</b> {undo || "the agent didn't say. Ask it before you approve if that matters here."}</div>}
      {edited && changes.length > 0 && <div className="undo">You changed the command, so the agent's description of it no longer applies.</div>}
      {editing ? (
        <textarea className="code-edit" aria-label="Command to run" value={cmd} onChange={(e) => setCmd(e.target.value)} rows={Math.min(14, cmd.split("\n").length + 1)} autoFocus />
      ) : (
        <pre className="code">{a.command}</pre>
      )}
      <div className="why">
        {(changes.length > 0 || undo) && !edited && "The agent wrote the description; the command is exactly what runs. "}Why it needs approval: {a.reason}.
      </div>
      {preview && <PreviewPanel p={preview} edited={!!preview.command && preview.command !== a.command} />}
      {denying ? (
        <form className="deny-row" onSubmit={(e) => { e.preventDefault(); deny(); }}
          onKeyDown={(e) => { if (e.key === "Escape") { setDenying(false); setTimeout(() => denyButton.current?.focus()); } }}>
          <input className="note" autoFocus aria-label="Tell the agent why (optional)" placeholder="Tell the agent why, or what to do instead (optional)" value={note} onChange={(e) => setNote(e.target.value)} />
          <button className="btn danger" type="submit">Deny</button>
          <button className="btn ghost" type="button" onClick={() => setDenying(false)}>Back</button>
        </form>
      ) : (
        <div className="approval-actions">
          <button className="btn approve" onClick={() => onDecide({ decision: "approve", edited_command: edited ? cmd : undefined })}>
            {edited ? "Run edited command" : page ? "Approve and open" : "Approve and run"}
          </button>
          {isShell && onPreview && (
            <button className="btn" disabled={preview?.loading} onClick={() => onPreview(edited ? cmd : undefined)}
              title="Run this with -WhatIf first: see what it would change, without changing anything">
              {preview?.results || preview?.error ? "Preview again" : "Preview"}
            </button>
          )}
          {isShell && <button className="btn" onClick={() => { setEditing(!editing); setCmd(a.command); }}>{editing ? "Cancel edit" : "Edit"}</button>}
          <span className="grow" />
          <button ref={denyButton} className="btn danger" onClick={() => setDenying(true)}>Deny…</button>
          {a.can_always && (
            <Menu label={<Icon name="more" size={16} />} title="More approval options" className="btn icon" up right>
              {(close) => (
                <div className="always">
                  <b>{isShell ? `Stop asking about ${several ? "these servers" : a.target}` : page ? "Stop asking about this site" : `Stop asking about ${toolLabel(a.tool)}`}</b>
                  <p>{isShell ? "This command and every later one in this chat, changes included, runs without your approval. Protected commands still ask."
                    : page ? "The agent may open any address on this site in this chat without your approval."
                    : "This call and every later one in this chat runs without your approval."}</p>
                  <button className="btn danger" onClick={() => { close(); onDecide({ decision: "always" }); }}>{page ? "Allow this site" : `Allow every ${isShell ? "command" : "call"}`} in this chat</button>
                </div>
              )}
            </Menu>
          )}
        </div>
      )}
    </section>
  );
}

/** A step's own words for the line: why the agent ran it. */
export const purposeOf = (t: ToolItem) => (t.name === "remote_powershell" && typeof t.input?.purpose === "string" ? t.input.purpose : "");

/** One step. home: the server this chat is about, so only commands that went elsewhere name theirs. */
export default function ToolCard({ t, since, onStop, home }: { t: ToolItem; since?: number; onStop?: () => void; home?: string }) {
  const [open, setOpen] = useState(false);
  const [stopping, setStopping] = useState(false);
  if (t.name === "render_chart") return <Chart spec={t.input} />;
  const m = t.meta || {};
  const isShell = t.name === "remote_powershell";
  const target = m.target || t.input?.host || (Array.isArray(t.input?.hosts) ? t.input.hosts.join(", ") : undefined);
  const command = m.command || t.input?.command; // an edited command is what ran
  const line = isShell ? command : t.name === "web_search" ? t.input?.query : t.name === "fetch_url" ? t.input?.url : JSON.stringify(t.input || {});
  const { changes, undo } = isShell ? claims(t.input) : { changes: [], undo: "" };
  const links: { title: string; url: string }[] = Array.isArray(m.links) ? m.links.filter((l: any) => /^https?:\/\//.test(l?.url)) : [];
  const state =
    t.status === "awaiting" ? <span className="warn">waiting for approval</span>
    : t.status === "next" ? <span>up next</span>
    : t.result === undefined ? <span className="ok">{stopping ? "stopping" : "running"} {since && <Elapsed since={since} />}</span>
    : m.skipped ? <span>{m.decision === "skipped" ? "not run: you sent a message first" : "not run"}</span>
    : m.stopped ? <span>you stopped this</span>
    : t.is_error ? <span className="danger-text">{m.decision && !/^approved|^auto/.test(m.decision) ? m.decision : "failed"}</span>
    : m.decision && m.decision !== "auto (read-only)" && m.decision !== "auto" ? <span>{m.decision}</span> : null;
  return (
    <div className={"tool" + (open ? " open" : "")}>
      <button className="tool-head" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name="chevron" size={13} className="chev" />
        <span className="tool-say">{purposeOf(t) || (isShell ? "Run a command" : toolLabel(t.name))}</span>
        {isShell && target && target !== home && <span className="tgt">{target}</span>}
        <span className="tool-meta">
          {state}
          {m.duration_ms !== undefined && <span className="tnum">{(m.duration_ms / 1000).toFixed(1)} s</span>}
        </span>
        <span className={"tool-cmd" + (line === "{}" ? " none" : "")}>{line === "{}" ? "no arguments" : line}</span>
      </button>
      {onStop && <button className="btn small tool-stop" disabled={stopping} title="Stop only this command. The agent carries on with the rest."
        onClick={() => { setStopping(true); onStop(); }}><Icon name="stop" size={13} /> Stop this command</button>}
      {open && (
        <div className="tool-body">
          {isShell && m.command && m.command !== t.input?.command && <div className="small muted">Edited before it ran. The agent proposed:</div>}
          {isShell && m.command && m.command !== t.input?.command && <pre className="code">{t.input?.command}</pre>}
          {isShell && m.command && m.command !== t.input?.command && <div className="small muted">What ran:</div>}
          {isShell ? <pre className="code">{command}</pre>
            : t.name !== "web_search" && <pre className="code">{JSON.stringify(t.input, null, 2)}</pre>}
          {changes.length > 0 && <Changes rows={changes} />}
          {undo && <div className="undo"><b>To undo:</b> {undo}</div>}
          {m.shortened && <div className="small muted">Long output: the agent got only its start and end.</div>}
          {links.length > 0 && <ul className="links">{links.map((l, i) => (
            <li key={i}><a href={l.url} target="_blank" rel="noreferrer noopener">{l.title || l.url}</a><span>{l.url.split("/")[2]}</span></li>))}</ul>}
          {t.result !== undefined && !m.provider_search && <pre className={"output" + (t.is_error ? " err" : "")}>{t.result || "(no output)"}</pre>}
        </div>
      )}
    </div>
  );
}
