import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Conversation, fmtTime, Host, Mode, wsUrl } from "../api";
import ModelSelect, { lastModel } from "../components/ModelSelect";
import ToolCard, { Approval, ApprovalCard, ToolItem } from "../components/ToolCard";
import { useMe } from "../me";

type Item =
  | { kind: "user"; text: string }
  | { kind: "assistant"; text: string; live?: boolean }
  | { kind: "notice"; text: string; error?: boolean }
  | ToolItem;

const MODE_INFO: Record<Mode, { label: string; hint: string }> = {
  approve: { label: "Approve", hint: "Changes wait for your approval; read-only commands run at once" },
  auto: { label: "Auto", hint: "Everything runs, except protected patterns" },
  readonly: { label: "Read-only", hint: "Anything that may change state is refused" },
};

function itemsFromMessages(messages: any[]): Item[] {
  const items: Item[] = [];
  const byId: Record<string, ToolItem> = {};
  for (const m of messages) {
    for (const b of m.content as any[]) {
      if (m.role === "user" && b.type === "text") items.push({ kind: "user", text: b.text });
      else if (b.type === "text" && b.text) items.push({ kind: "assistant", text: b.text });
      else if (b.type === "tool_use" || b.type === "server_tool_use") {
        const t: ToolItem = { kind: "tool", id: b.id, name: b.name, input: b.input, status: "done" };
        byId[b.id] = t;
        items.push(t);
      } else if (b.type === "tool_result" && byId[b.tool_use_id]) {
        const t = byId[b.tool_use_id];
        t.result = typeof b.content === "string" ? b.content : JSON.stringify(b.content);
        t.is_error = b.is_error;
        t.meta = m.meta?.tools?.[b.tool_use_id];
      } else if (b.type === "web_search_tool_result" && byId[b.tool_use_id]) {
        const r = Array.isArray(b.content) ? b.content.map((x: any) => `${x.title}\n${x.url}`).join("\n\n") : JSON.stringify(b.content);
        byId[b.tool_use_id].result = r;
      }
    }
  }
  return items;
}

export default function Chat() {
  const { can } = useMe();
  const [allUsers, setAllUsers] = useState(false);
  const { id } = useParams();
  const cid = id ? Number(id) : null;
  const nav = useNavigate();
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [conv, setConv] = useState<Conversation | null>(null);
  const [hosts, setHosts] = useState<Host[]>([]);
  const [items, setItems] = useState<Item[]>([]);
  const [approvals, setApprovals] = useState<Record<string, Approval>>({});
  const [running, setRunning] = useState(false);
  const [input, setInput] = useState("");
  const [tokens, setTokens] = useState({ in: 0, out: 0 });
  const [filter, setFilter] = useState("");
  const wsRef = useRef<WebSocket | null>(null);
  const pendingSend = useRef<string | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const scrollRef = useRef<HTMLDivElement>(null);

  const loadConvs = useCallback(() => api<Conversation[]>(`/api/conversations${allUsers ? "?all=true" : ""}`).then(setConvs), [allUsers]);
  useEffect(() => {
    loadConvs();
    api<Host[]>("/api/hosts").then(setHosts);
  }, [loadConvs]);

  // Load conversation + open its socket
  useEffect(() => {
    setItems([]);
    setApprovals({});
    setRunning(false);
    setTokens({ in: 0, out: 0 });
    loadConvs();
    if (!cid) {
      setConv(null);
      return;
    }
    let closed = false;
    let ws: WebSocket;
    const initial = sessionStorage.getItem(`hz-initial-${cid}`); // set by the Ctrl+K command bar
    if (initial) {
      sessionStorage.removeItem(`hz-initial-${cid}`);
      pendingSend.current = initial;
    }
    api(`/api/conversations/${cid}`).then((c) => {
      setConv(c);
      setItems(itemsFromMessages(c.messages));
      const connect = () => {
        ws = new WebSocket(wsUrl(`/ws/conversations/${cid}`));
        wsRef.current = ws;
        ws.onmessage = (e) => handle(JSON.parse(e.data));
        ws.onopen = () => {
          const text = pendingSend.current;
          if (text) {
            pendingSend.current = null;
            setItems((its) => [...its, { kind: "user", text }]);
            ws.send(JSON.stringify({ type: "user_message", text }));
          }
        };
        ws.onclose = () => {
          if (!closed) setTimeout(connect, 1500);
        };
      };
      connect();
    }).catch(() => nav("/chat"));
    return () => {
      closed = true;
      ws?.close();
    };
  }, [cid]);

  const handle = (ev: any) => {
    switch (ev.type) {
      case "snapshot":
        setRunning(ev.running);
        setApprovals(Object.fromEntries((ev.pending_approvals || []).map((a: Approval) => [a.tool_use_id, a])));
        break;
      case "turn_start":
        setRunning(true);
        break;
      case "turn_end":
        setRunning(false);
        setApprovals({});
        loadConvs();
        break;
      case "title":
        setConv((c) => (c ? { ...c, title: ev.title } : c));
        break;
      case "text_delta":
        setItems((its) => {
          const last = its[its.length - 1];
          if (last?.kind === "assistant" && last.live) return [...its.slice(0, -1), { ...last, text: last.text + ev.text }];
          return [...its, { kind: "assistant", text: ev.text, live: true }];
        });
        break;
      case "assistant_message":
        setItems((its) => {
          let base = its;
          while (base.length && base[base.length - 1].kind === "assistant" && (base[base.length - 1] as any).live) base = base.slice(0, -1);
          return [...base, ...itemsFromMessages([{ role: "assistant", content: ev.content }])];
        });
        break;
      case "tool_start":
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id ? { ...t, status: "running", meta: { ...t.meta, target: ev.target } } : t)));
        break;
      case "approval_request":
        setApprovals((a) => ({ ...a, [ev.tool_use_id]: ev }));
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id ? { ...t, status: "awaiting" } : t)));
        break;
      case "approval_resolved":
        setApprovals((a) => Object.fromEntries(Object.entries(a).filter(([, v]) => v.approval_id !== ev.approval_id)));
        break;
      case "tool_result":
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id
          ? { ...t, status: "done", result: ev.output, is_error: ev.is_error, meta: ev } : t)));
        break;
      case "usage":
        setTokens((t) => ({ in: t.in + (ev.input_tokens || 0), out: t.out + (ev.output_tokens || 0) }));
        break;
      case "notice":
        setItems((its) => [...its, { kind: "notice", text: ev.text }]);
        break;
      case "error":
        setItems((its) => [...its, { kind: "notice", text: ev.message, error: true }]);
        break;
      case "conversation_updated":
        setConv((c) => (c ? { ...c, ...ev } : c));
        break;
    }
  };

  useEffect(() => {
    if (stick.current) endRef.current?.scrollIntoView({ block: "end" });
  }, [items, approvals]);

  const patch = async (fields: Partial<Conversation>) => {
    if (!conv) return;
    const c = await api(`/api/conversations/${conv.id}`, { method: "PATCH", body: fields });
    setConv({ ...conv, ...c, host_name: hosts.find((h) => h.id === c.host_id)?.name });
    loadConvs();
  };

  const newChat = async (opts: Partial<Conversation> = {}) => {
    // Start from this chat's choices if it's ours, else from the model last picked.
    const base = conv && conv.mine !== false
      ? { model: conv.model, mode: conv.mode, host_id: conv.host_id, connection_id: conv.connection_id }
      : lastModel();
    const c = await api("/api/conversations", { body: { ...base, ...opts } });
    await loadConvs();
    nav(`/chat/${c.id}`);
    return c;
  };

  const sendText = async (text: string) => {
    // Slash commands
    const [cmd, ...rest] = text.trim().split(/\s+/);
    const arg = rest.join(" ");
    if (cmd === "/connect" || cmd === "/host") {
      const h = hosts.find((x) => x.name.toLowerCase() === arg.toLowerCase() || x.address.toLowerCase() === arg.toLowerCase());
      if (!h) return setItems((its) => [...its, { kind: "notice", text: `No server named "${arg}". Servers appear under Sessions after they connect.`, error: true }]);
      if (conv) await patch({ host_id: h.id });
      else await newChat({ host_id: h.id });
      return setItems((its) => [...its, { kind: "notice", text: `Attached ${h.name}.` }]);
    }
    if (cmd === "/mode" && ["approve", "auto", "readonly"].includes(arg)) return patch({ mode: arg as Mode });
    if (cmd === "/model" && arg) return patch({ model: arg });
    if (cmd === "/new" || cmd === "/clear") return newChat();
    if (cmd === "/console" && conv?.host_id) return nav(`/console/${conv.host_id}`);
    if (cmd === "/help") {
      return setItems((its) => [...its, { kind: "notice", text: "Commands: /connect <host>, /mode approve|auto|readonly, /model <id>, /new, /console, /stop. Anything else goes to the agent." }]);
    }
    if (cmd === "/stop") return wsRef.current?.send(JSON.stringify({ type: "stop" }));

    if (!conv) {
      pendingSend.current = text; // sent once the new conversation's socket opens
      await newChat();
      return;
    }
    setItems((its) => [...its, { kind: "user", text }]);
    stick.current = true;
    const send = () => wsRef.current?.send(JSON.stringify({ type: "user_message", text }));
    if (wsRef.current?.readyState === WebSocket.OPEN) send();
    else wsRef.current?.addEventListener("open", send, { once: true });
  };

  const decide = (a: Approval, d: any) => {
    wsRef.current?.send(JSON.stringify({ type: "approval", approval_id: a.approval_id, ...d }));
  };

  const mine = !conv || conv.mine !== false;
  const canRun = can("operator") && mine;
  const shown = convs.filter((c) => !filter || `${c.title} ${c.host_name || ""}`.toLowerCase().includes(filter.toLowerCase()));
  const pending = Object.values(approvals);

  return (
    <div className="chat-layout">
      <div className="conv-list">
        {can("operator") && <button className="btn primary full" onClick={() => newChat({ host_id: null as any })}>+ New chat</button>}
        <input className="search" placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        {can("admin") && <label className="check small"><input type="checkbox" checked={allUsers} onChange={(e) => setAllUsers(e.target.checked)} /> Everyone's chats</label>}
        <div className="conv-scroll">
          {shown.map((c) => (
            <Link key={c.id} to={`/chat/${c.id}`} className={"conv" + (c.id === cid ? " active" : "")}>
              <div className="conv-title">
                {c.running && <span className="live-dot" />}
                {c.title}
              </div>
              <div className="muted small">
                {c.host_name ? `${c.host_name} · ` : ""}
                {allUsers && c.owner ? `${c.owner} · ` : ""}
                {fmtTime(c.updated_at)}
              </div>
            </Link>
          ))}
        </div>
      </div>

      <div className="chat">
        <div className="chat-head">
          <div className="chat-title">{conv?.title || "New chat"}</div>
          <fieldset className="head-controls" disabled={!canRun}>
          <ModelSelect value={conv?.model || lastModel().model || "sonnet"} connectionId={conv ? conv.connection_id : lastModel().connection_id}
            onChange={(m, c) => (conv ? patch({ model: m, connection_id: c }) : newChat({ model: m, connection_id: c }))} />
          <div className="seg" title={MODE_INFO[conv?.mode || "approve"].hint}>
            {(Object.keys(MODE_INFO) as Mode[]).map((m) => (
              <button key={m} className={(conv?.mode || "approve") === m ? `on mode-${m}` : ""} onClick={() => (conv ? patch({ mode: m }) : newChat({ mode: m }))}>
                {MODE_INFO[m].label}
              </button>
            ))}
          </div>
          <select className="host-select" value={conv?.host_id ?? ""} onChange={(e) => {
            const v = e.target.value ? Number(e.target.value) : null;
            conv ? patch({ host_id: v }) : newChat({ host_id: v as any });
          }}>
            <option value="">No host attached</option>
            {hosts.filter((h) => h.connected || h.id === conv?.host_id).map((h) => <option key={h.id} value={h.id}>{h.name}{h.connected ? " ● connected" : " (session ended)"}</option>)}
          </select>
          <button className={`btn small ${conv?.web_search ? "" : "ghost"}`} aria-pressed={!!conv?.web_search}
            title="Let the agent search the web in this chat. Off by default: with it on, models tend to search on every reply."
            onClick={() => (conv ? patch({ web_search: !conv.web_search }) : newChat({ web_search: true }))}>
            Web search {conv?.web_search ? "on" : "off"}
          </button>
          </fieldset>
          {conv?.host_id && canRun && <Link className="btn ghost small" to={`/console/${conv.host_id}`}>Open console</Link>}
        </div>

        <div className="messages" ref={scrollRef} onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}>
          {!items.length && (
            <div className="empty">
              <h2>What are we fixing?</h2>
              <p className="muted">Attach a host, pick an approval mode, and describe the problem.</p>
              <div className="suggestions">
                {["Why is the server slow right now?", "Check disk space and what is using it", "Which automatic services are stopped and why?", "Summarise errors in the event logs from the last 24h"].map((s) => (
                  <button key={s} className="btn ghost" onClick={() => setInput(s)}>{s}</button>
                ))}
              </div>
            </div>
          )}
          {items.map((it, i) => {
            if (it.kind === "user") return <div key={i} className="msg user">{it.text}</div>;
            if (it.kind === "assistant")
              return (
                <div key={i} className="msg assistant md">
                  <ReactMarkdown remarkPlugins={[remarkGfm]}>{it.text}</ReactMarkdown>
                </div>
              );
            if (it.kind === "notice") return <div key={i} className={"notice" + (it.error ? " error" : "")}>{it.text}</div>;
            const a = approvals[it.id];
            return (
              <div key={it.id + i}>
                <ToolCard t={it} />
                {a && (canRun ? <ApprovalCard a={a} onDecide={(d) => decide(a, d)} />
                  : <div className="notice">Waiting for {conv?.owner || "the chat's owner"} to approve this command.</div>)}
              </div>
            );
          })}
          {running && !pending.length && <div className="thinking"><span /><span /><span /></div>}
          <div ref={endRef} />
        </div>

        {!canRun ? <div className="composer muted small">{!mine
          ? `This is ${conv?.owner || "someone else"}'s chat. You can read it; only they can use it.`
          : "Your account is view-only. Ask an admin for the operator role to run the agent."}</div> : <div className="composer">
          <textarea
            placeholder={conv?.host_name ? `Ask about ${conv.host_name}… (/help for commands)` : "Describe the problem… (/connect <host> to attach a server)"}
            value={input}
            rows={Math.min(8, Math.max(2, input.split("\n").length))}
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                if (input.trim() && !running) {
                  sendText(input);
                  setInput("");
                }
              }
            }}
          />
          <div className="composer-bar">
            <span className="muted small">
              {tokens.in + tokens.out > 0 && `${tokens.in.toLocaleString()} in · ${tokens.out.toLocaleString()} out tokens this session`}
            </span>
            <span className="grow" />
            {running ? (
              <button className="btn danger" onClick={() => wsRef.current?.send(JSON.stringify({ type: "stop" }))}>Stop</button>
            ) : (
              <button className="btn primary" disabled={!input.trim()} onClick={() => { sendText(input); setInput(""); }}>Send</button>
            )}
          </div>
        </div>}
      </div>
    </div>
  );
}
