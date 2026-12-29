import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api } from "../api";
import { claims, toolLabel } from "../components/ToolCard";
import { Mark } from "../components/Icon";

/** A clean, light print layout of one chat. The browser's Print > Save as PDF makes the file: no server-side PDF. */
export default function PrintChat({ id }: { id: number }) {
  const [c, setC] = useState<any>(null);
  const [error, setError] = useState("");
  const [outputs, setOutputs] = useState(true);
  const [withNote, setWithNote] = useState(true);
  const note = localStorage.getItem(`tether-note-${id}`) || "";

  useEffect(() => {
    api(`/api/conversations/${id}`).then((r) => {
      setC(r);
      document.title = `${r.title} · Tether`;
    }).catch((e) => setError(e.message));
    document.documentElement.classList.add("print-page");
    return () => document.documentElement.classList.remove("print-page");
  }, [id]);

  if (error) return <div className="print-doc"><p>{error}</p></div>;
  if (!c) return <div className="print-doc"><p>Loading…</p></div>;

  const fmt = (ts: number) => new Date(ts * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  const results = new Map<string, any>();
  for (const m of c.messages) for (const b of m.content) if (b.type === "tool_result") results.set(String(b.tool_use_id), { ...b, meta: m.meta?.tools?.[b.tool_use_id] });
  const servers = c.host_names?.length ? c.host_names.join(", ") : c.host_name || "None";
  const first = c.messages[0]?.created_at, last = c.messages[c.messages.length - 1]?.created_at;

  return (
    <div className="print-doc">
      <div className="print-bar no-print">
        <button className="pbtn primary" onClick={() => window.print()}>Save as PDF / Print</button>
        <label><input type="checkbox" checked={outputs} onChange={(e) => setOutputs(e.target.checked)} /> Command output</label>
        {note && <label><input type="checkbox" checked={withNote} onChange={(e) => setWithNote(e.target.checked)} /> Ticket note</label>}
        <span className="pmuted">In the print dialog, pick "Save as PDF" as the printer.</span>
      </div>

      <header className="print-head">
        <div className="print-brand"><Mark size={18} /> Tether</div>
        <h1>{c.title}</h1>
        <table className="print-meta">
          <tbody>
            <tr><th>Servers</th><td>{servers}</td><th>Model</th><td>{c.model === "tether:auto" ? "Tether Auto" : c.model}</td></tr>
            <tr><th>Engineer</th><td>{c.owner || c.created_by || ""}</td><th>Approval mode</th><td>{c.mode}</td></tr>
            <tr><th>Started</th><td>{first ? fmt(first) : ""}</td><th>Last activity</th><td>{last ? fmt(last) : ""}</td></tr>
            <tr><th>Exported</th><td colSpan={3}>{fmt(Date.now() / 1000)}</td></tr>
          </tbody>
        </table>
      </header>

      {c.ticket && <section className="print-box"><h2>Ticket</h2><pre className="print-pre">{c.ticket}</pre></section>}
      {note && withNote && <section className="print-box"><h2>Ticket note</h2><pre className="print-pre">{note}</pre></section>}

      <h2 className="print-h2">Conversation</h2>
      {c.messages.map((m: any, i: number) => (
        <div key={i}>
          {m.content.map((b: any, j: number) => {
            if (m.role === "user" && b.type === "text" && b.text?.trim())
              return <div key={j} className="p-msg p-user"><div className="p-who">{c.owner || "Engineer"}</div><div className="p-text">{b.text}</div></div>;
            if (b.type === "attachment")
              return <div key={j} className="p-file">Attached: {b.name}</div>;
            if (m.role === "assistant" && b.type === "text" && b.text?.trim())
              return <div key={j} className="p-msg"><div className="p-who">Agent</div><div className="p-md"><ReactMarkdown remarkPlugins={[remarkGfm]}>{b.text}</ReactMarkdown></div></div>;
            if (b.name === "update_plan") return null;
            if (b.type === "tool_use" || b.type === "server_tool_use") {
              const r = results.get(String(b.id));
              const meta = r?.meta || {};
              const shell = b.name === "remote_powershell";
              const where = meta.target || (Array.isArray(b.input?.hosts) ? b.input.hosts.join(", ") : b.input?.host) || "";
              const body = typeof r?.content === "string" ? r.content : r ? JSON.stringify(r.content) : "";
              return (
                <div key={j} className={"p-tool" + (r?.is_error ? " p-err" : "")}>
                  <div className="p-tool-head">
                    <b>{toolLabel(b.name)}</b>{where && <> on {where}</>}
                    {meta.decision && <span className="p-tag">{meta.decision}</span>}
                    {r?.is_error && <span className="p-tag p-bad">failed</span>}
                  </div>
                  {shell && b.input?.purpose && <div className="p-purpose">{b.input.purpose}</div>}
                  {shell && claims(b.input).undo && <div className="p-purpose">To undo: {claims(b.input).undo}</div>}
                  {shell && meta.command && meta.command !== b.input?.command && <div className="p-purpose">Edited by the engineer before it ran. Proposed: <code>{b.input?.command}</code></div>}
                  <pre className="print-pre p-cmd">{shell ? meta.command || b.input?.command : b.name === "web_search" ? b.input?.query : JSON.stringify(b.input, null, 2)}</pre>
                  {outputs && body && <pre className="print-pre p-out">{body.length > 6000 ? body.slice(0, 6000) + `\n[... ${(body.length - 6000).toLocaleString()} more characters]` : body}</pre>}
                </div>
              );
            }
            return null;
          })}
        </div>
      ))}
      <footer className="print-foot">Exported from Tether. Commands and their results are also kept in the audit log.</footer>
    </div>
  );
}
