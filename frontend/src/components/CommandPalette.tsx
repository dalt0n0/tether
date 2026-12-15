import { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, Host } from "../api";
import { useMe } from "../me";

/**
 * Ctrl+K command bar. One line gets you a remote session:
 *   ps <host>            open an interactive console on a host
 *   fix <host> <problem> start an agent conversation on the host with that task
 *   auto <host> <task>   same, in auto mode
 *   wf <workflow> <host> run a workflow
 */
export default function CommandPalette() {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const [hosts, setHosts] = useState<Host[]>([]);
  const [wfs, setWfs] = useState<any[]>([]);
  const [sel, setSel] = useState(0);
  const nav = useNavigate();
  const wfOn = !!useMe().me?.workflows_enabled;

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setOpen((o) => !o);
      }
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, []);
  useEffect(() => {
    if (open) {
      setQ("");
      setSel(0);
      api<Host[]>("/api/hosts").then((hs) => setHosts(hs.filter((h) => h.connected)));
      if (wfOn) api("/api/workflows").then(setWfs);
    }
  }, [open]);

  const findHost = (s: string) => hosts.find((h) => h.name.toLowerCase() === s.toLowerCase()) || hosts.find((h) => h.name.toLowerCase().startsWith(s.toLowerCase()));

  const startChat = async (host: Host, text: string, mode?: string) => {
    const c = await api("/api/conversations", { body: { host_id: host.id, mode } });
    sessionStorage.setItem(`hz-initial-${c.id}`, text);
    nav(`/chat/${c.id}`);
  };

  const actions = useMemo(() => {
    const out: { label: string; hint?: string; run: () => void }[] = [];
    const [verb, a1 = "", ...rest] = q.trim().split(/\s+/);
    const tail = rest.join(" ");
    const v = (verb || "").toLowerCase();
    if (v === "connect" || v === "new") {
      out.push({ label: "Create a connect command for a server", hint: "one-time, elevated PowerShell", run: () => nav(`/sessions?new=${encodeURIComponent([a1, ...rest].join(" "))}`) });
    } else if (["ps", "console"].includes(v)) {
      hosts.filter((h) => !a1 || h.name.toLowerCase().includes(a1.toLowerCase())).slice(0, 8).forEach((h) =>
        out.push({ label: `Open console on ${h.name}`, hint: h.last_info?.OS || h.address, run: () => nav(`/console/${h.id}`) }));
    } else if (["fix", "ask", "auto", "ro"].includes(v)) {
      const h = a1 ? findHost(a1) : undefined;
      const mode = v === "auto" ? "auto" : v === "ro" ? "readonly" : "approve";
      if (h) out.push({ label: `Agent on ${h.name} (${mode}): ${tail || "…type the problem"}`, run: () => tail && startChat(h, tail, mode) });
      else hosts.slice(0, 8).forEach((x) => out.push({ label: `${v} ${x.name} <problem>`, hint: x.address, run: () => setQ(`${v} ${x.name} `) }));
    } else if (v === "wf" && wfOn) {
      wfs.filter((w) => !a1 || w.slug.includes(a1) || w.name.toLowerCase().includes(a1.toLowerCase())).slice(0, 8).forEach((w) => {
        const h = rest[0] ? findHost(rest[0]) : undefined;
        out.push({
          label: h ? `Run “${w.name}” on ${h.name}` : `wf ${w.slug} <host>`,
          hint: w.description,
          run: async () => {
            if (!h) return setQ(`wf ${w.slug} `);
            const r = await api(`/api/workflows/${w.id}/run`, { body: { host_id: h.id, args: rest.slice(1).join(" ") } });
            nav(`/chat/${r.conversation_id}`);
          },
        });
      });
    } else {
      const ql = q.toLowerCase();
      if (!hosts.length && (!ql || "connect".includes(ql))) out.push({ label: "No servers connected. Create a connect command", hint: "connect", run: () => nav("/sessions?new=") });
      hosts.filter((h) => !ql || h.name.toLowerCase().includes(ql)).slice(0, 6).forEach((h) => {
        out.push({ label: `Console: ${h.name}`, hint: "ps " + h.name, run: () => nav(`/console/${h.id}`) });
        out.push({ label: `Troubleshoot: ${h.name}`, hint: "fix " + h.name + " <problem>", run: () => setQ(`fix ${h.name} `) });
      });
      [["Chat", "/chat"], ["Dashboard", "/dashboard"], ["Sessions", "/sessions"], ...(wfOn ? [["Workflows", "/workflows"]] : []), ["Audit log", "/audit"], ["Settings", "/settings"]]
        .filter(([l]) => !ql || l.toLowerCase().includes(ql)).forEach(([l, p]) => out.push({ label: `Go to ${l}`, run: () => nav(p) }));
    }
    return out;
  }, [q, hosts, wfs, wfOn]);

  if (!open) return null;
  const go = (i: number) => {
    const a = actions[i];
    if (!a) return;
    a.run();
    if (!a.label.includes("<") && !a.label.includes("…type")) setOpen(false);
  };
  return (
    <div className="modal-bg top" onClick={() => setOpen(false)}>
      <div className="palette" onClick={(e) => e.stopPropagation()}>
        <input
          autoFocus
          value={q}
          placeholder="connect · ps dc01 · fix web02 IIS returns 503 · auto sql01 clear tempdb"
          onChange={(e) => { setQ(e.target.value); setSel(0); }}
          onKeyDown={(e) => {
            if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(actions.length - 1, s + 1)); }
            if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
            if (e.key === "Enter") go(sel);
          }}
        />
        <div className="palette-list">
          {actions.map((a, i) => (
            <div key={i} className={"menu-item" + (i === sel ? " sel" : "")} onMouseEnter={() => setSel(i)} onClick={() => go(i)}>
              <div>{a.label}</div>
              {a.hint && <div className="muted small">{a.hint}</div>}
            </div>
          ))}
          {!actions.length && <div className="muted pad small">No matches</div>}
        </div>
        <div className="palette-foot muted small">
          <code>ps &lt;host&gt;</code> console · <code>fix &lt;host&gt; &lt;problem&gt;</code> agent (approve) · <code>auto</code> / <code>ro</code> other modes{wfOn && <> · <code>wf &lt;workflow&gt; &lt;host&gt;</code></>}
        </div>
      </div>
    </div>
  );
}
