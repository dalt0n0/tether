import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Conversation, fmtTime, Host, Mode, wsUrl } from "../api";
import ModelSelect, { lastModel } from "../components/ModelSelect";
import ToolCard, { Approval, ApprovalCard, nodeFor, ToolItem } from "../components/ToolCard";
import Icon from "../components/Icon";
import { ACCEPT, FileRef, forgetUpload, Pending, PendingFiles, SentFiles, uploadFile } from "../components/Attachments";
import { useMe } from "../me";

type Item =
  | { kind: "user"; text: string; files?: FileRef[] }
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
  // A Map, not an object: tool ids come from the model, and an id such as __proto__ must stay a plain key.
  const byId = new Map<string, ToolItem>();
  for (const m of messages) {
    if (m.role === "user") {
      // One step per typed message: its files, then its text (tool results in the same message come after).
      const files = (m.content as any[]).filter((b) => b.type === "attachment") as FileRef[];
      const text = (m.content as any[]).filter((b) => b.type === "text").map((b) => b.text).join("\n");
      if (files.length || text) items.push({ kind: "user", text, files });
    }
    for (const b of m.content as any[]) {
      if (m.role === "user" && (b.type === "text" || b.type === "attachment")) continue;
      else if (b.type === "text" && b.text) items.push({ kind: "assistant", text: b.text });
      else if (b.type === "tool_use" || b.type === "server_tool_use") {
        const t: ToolItem = { kind: "tool", id: b.id, name: b.name, input: b.input, status: "done" };
        byId.set(String(b.id), t);
        items.push(t);
      } else if (b.type === "tool_result" && byId.has(String(b.tool_use_id))) {
        const t = byId.get(String(b.tool_use_id))!;
        t.result = typeof b.content === "string" ? b.content : JSON.stringify(b.content);
        t.is_error = b.is_error;
        t.meta = m.meta?.tools?.[b.tool_use_id];
      } else if (b.type === "web_search_tool_result" && byId.has(String(b.tool_use_id))) {
        const r = Array.isArray(b.content) ? b.content.map((x: any) => `${x.title}\n${x.url}`).join("\n\n") : JSON.stringify(b.content);
        byId.get(String(b.tool_use_id))!.result = r;
      }
    }
  }
  return items;
}

export default function Chat() {
  const { can } = useMe();
  const [listOpen, setListOpen] = useState(false); // phones: the chat list replaces the chat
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
  const [files, setFiles] = useState<Pending[]>([]);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const [tokens, setTokens] = useState({ in: 0, out: 0 });
  const [filter, setFilter] = useState("");
  const wsRef = useRef<WebSocket | null>(null);
  const pendingSend = useRef<{ text: string; files: FileRef[] } | null>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const scrollRef = useRef<HTMLDivElement>(null);

  const loadConvs = useCallback(() => api<Conversation[]>("/api/conversations").then(setConvs), []);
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
      pendingSend.current = { text: initial, files: [] };
    }
    api(`/api/conversations/${cid}`).then((c) => {
      setConv(c);
      setItems(itemsFromMessages(c.messages));
      const connect = () => {
        ws = new WebSocket(wsUrl(`/ws/conversations/${cid}`));
        wsRef.current = ws;
        ws.onmessage = (e) => handle(JSON.parse(e.data));
        ws.onopen = () => {
          const p = pendingSend.current;
          if (p) {
            pendingSend.current = null;
            setItems((its) => [...its, { kind: "user", text: p.text, files: p.files }]);
            ws.send(JSON.stringify({ type: "user_message", text: p.text, attachments: p.files.map((f) => f.id) }));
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
        // A stopped turn sends no result for the step it was on; show it as the server stores it.
        setItems((its) => its.map((t) => (t.kind === "tool" && (t.status === "running" || t.status === "awaiting")
          ? { ...t, status: "done", is_error: true, result: t.result ?? "Interrupted by the user." } : t)));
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

  const addFiles = (list: FileList | File[] | null) => {
    const picked = Array.from(list || []);
    if (!picked.length) return;
    const room = Math.max(0, 10 - files.length);
    const added: Pending[] = picked.map((f, i) => ({
      key: `${Date.now()}-${i}-${f.name}`, name: f.name || "pasted-image.png", size: f.size,
      error: i >= room ? "Up to 10 files can go with one message." : undefined,
    }));
    setFiles((fs) => [...fs, ...added]);
    added.forEach((p, i) => {
      if (p.error) return;
      uploadFile(picked[i])
        .then((ref) => setFiles((fs) => {
          if (!fs.some((x) => x.key === p.key)) { forgetUpload(ref.id); return fs; } // removed while uploading
          return fs.map((x) => (x.key === p.key ? { ...x, ref } : x));
        }))
        .catch((e) => setFiles((fs) => fs.map((x) => (x.key === p.key ? { ...x, error: e.message } : x))));
    });
  };
  const removeFile = (key: string) => {
    const f = files.find((x) => x.key === key);
    if (f?.ref) forgetUpload(f.ref.id);
    setFiles((fs) => fs.filter((x) => x.key !== key));
  };
  const uploading = files.some((f) => !f.ref && !f.error);
  const ready = files.filter((f) => f.ref).map((f) => f.ref!);
  const canSend = (!!input.trim() || ready.length > 0) && !uploading && !running;
  const submit = () => {
    if (!canSend) return;
    sendText(input, ready);
    setInput("");
    setFiles([]); // refused files go too: their message is on the chip, and they were never stored
  };

  const sendText = async (text: string, attached: FileRef[] = []) => {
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
      pendingSend.current = { text, files: attached }; // sent once the new conversation's socket opens
      await newChat();
      return;
    }
    setItems((its) => [...its, { kind: "user", text, files: attached }]);
    stick.current = true;
    const send = () => wsRef.current?.send(JSON.stringify({ type: "user_message", text, attachments: attached.map((f) => f.id) }));
    if (wsRef.current?.readyState === WebSocket.OPEN) send();
    else wsRef.current?.addEventListener("open", send, { once: true });
  };

  const decide = (a: Approval, d: any) => {
    wsRef.current?.send(JSON.stringify({ type: "approval", approval_id: a.approval_id, ...d }));
  };

  const { me } = useMe();
  const removeChat = async (c: Conversation) => {
    if (!confirm(`Delete "${c.title}"?\n\nThe whole conversation is removed and can't be recovered. The audit log keeps its commands.`)) return;
    await api(`/api/conversations/${c.id}`, { method: "DELETE" });
    if (c.id === cid) nav("/chat");
    else loadConvs();
  };
  const mine = !conv || conv.mine !== false;
  const canRun = can("operator") && mine;
  const shown = convs.filter((c) => !filter || `${c.title} ${c.host_name || ""}`.toLowerCase().includes(filter.toLowerCase()));
  const pending = Object.values(approvals);
  // Where the energized path stops: the first step waiting on a person, else the end of the run.
  const firstWait = items.findIndex((x) => x.kind === "tool" && (approvals[x.id] || x.status === "awaiting"));
  const activeIdx = firstWait >= 0 ? firstWait : items.length;

  return (
    <div className={"chat-layout" + (listOpen ? " list-open" : "")}>
      <div className="conv-list">
        {can("operator") && <button className="btn full" onClick={() => { setListOpen(false); newChat({ host_id: null as any }); }}><Icon name="plus" size={15} /> New chat</button>}
        <input className="search" placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <div className="conv-scroll">
          {shown.map((c) => (
            <div key={c.id} className="conv-row">
              <Link to={`/chat/${c.id}`} className={"conv" + (c.id === cid ? " active" : "")} onClick={() => setListOpen(false)}>
                <div className="conv-title">
                  {c.running && <span className="live-dot" />}
                  {c.title}
                </div>
                <div className="muted small">
                  {c.host_name ? `${c.host_name} · ` : ""}
                  {fmtTime(c.updated_at)}
                </div>
              </Link>
              {can("operator") && <button className="conv-del" title="Delete chat" aria-label={`Delete chat: ${c.title}`} onClick={() => removeChat(c)}>
                <Icon name="trash" size={14} />
              </button>}
            </div>
          ))}
        </div>
      </div>

      <div className="chat">
        <div className="chat-head">
          <div className="f title-cell">
            <button className="btn ghost small mobile-only" onClick={() => setListOpen(true)} aria-label="Show chats"><Icon name="chevron" size={14} className="flip" /> Chats</button>
            <div className="chat-title">{conv?.title || "New chat"}{conv?.owner && !mine && <span className="owner"> · {conv.owner}'s chat</span>}</div>
          </div>
          <fieldset className="head-controls" disabled={!canRun}>
          <div className="f">
            <span className="label">Server</span>
            <select className="host-select" aria-label="Attached server" value={conv?.host_id ?? ""} onChange={(e) => {
              const v = e.target.value ? Number(e.target.value) : null;
              conv ? patch({ host_id: v }) : newChat({ host_id: v as any });
            }}>
              <option value="">None attached</option>
              {hosts.filter((h) => h.connected || h.id === conv?.host_id).map((h) => <option key={h.id} value={h.id}>{h.name}{h.connected ? "" : " (session ended)"}</option>)}
            </select>
          </div>
          <div className="f">
            <span className="label">Model</span>
            <ModelSelect value={conv?.model || lastModel().model || "sonnet"} connectionId={conv ? conv.connection_id : lastModel().connection_id}
              onChange={(m, c) => (conv ? patch({ model: m, connection_id: c }) : newChat({ model: m, connection_id: c }))} />
          </div>
          <div className="f">
            <span className="label">Mode</span>
            <div className="seg" title={MODE_INFO[conv?.mode || "approve"].hint}>
              {(Object.keys(MODE_INFO) as Mode[]).map((m) => (
                <button key={m} className={(conv?.mode || "approve") === m ? `on mode-${m}` : ""} onClick={() => (conv ? patch({ mode: m }) : newChat({ mode: m }))}>
                  {MODE_INFO[m].label}
                </button>
              ))}
            </div>
          </div>
          </fieldset>
          <div className="f tools">
            <button className="btn small" aria-pressed={!!conv?.web_search} disabled={!canRun}
              title="Let the agent search the web in this chat. Off by default: with it on, models tend to search on every reply."
              onClick={() => (conv ? patch({ web_search: !conv.web_search }) : newChat({ web_search: true }))}>
              <Icon name="globe" size={14} /><span className="btn-text"> Web</span>
            </button>
            {conv?.host_id && canRun && <Link className="btn small" to={`/console/${conv.host_id}`} title="Open the PowerShell console on this server" aria-label="Console"><Icon name="console" size={14} /><span className="btn-text"> Console</span></Link>}
          </div>
        </div>

        <div className="messages" ref={scrollRef} onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
        }}>
          {!items.length && (
            <div className="empty">
              <h2>What are we fixing?</h2>
              <p>Attach a server, pick an approval mode, and describe the problem. Every step the agent takes lands on the line below it.</p>
              <div className="suggestions">
                {["Why is the server slow right now?", "Check disk space and what is using it", "Which automatic services are stopped, and why?", "Summarise errors in the event logs from the last 24 hours"].map((s) => (
                  <button key={s} onClick={() => setInput(s)}><Icon name="arrow" size={15} />{s}</button>
                ))}
              </div>
            </div>
          )}
          {items.length > 0 && <div className="run">
          {items.map((it, i) => {
            const lit = (running || pending.length > 0) && i < activeIdx ? " lit" : "";
            if (it.kind === "user")
              return (
                <div key={i} className={"step user-step" + lit}>
                  <span className="node user" />
                  <div className="who">{conv?.owner && !mine ? conv.owner : me?.display_name || me?.username || "You"}</div>
                  <SentFiles files={it.files || []} />
                  {it.text && <div className="msg user">{it.text}</div>}
                </div>
              );
            if (it.kind === "assistant")
              return (
                <div key={i} className={"step" + (it.live ? " lit" : lit)}>
                  <span className="node text" />
                  <div className="msg assistant md">
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{it.text}</ReactMarkdown>
                  </div>
                </div>
              );
            if (it.kind === "notice")
              return (
                <div key={i} className={"step" + lit}>
                  <span className={"node " + (it.error ? "fault" : "note")} />
                  <div className={"notice" + (it.error ? " error" : "")}>{it.text}</div>
                </div>
              );
            const a = approvals[it.id];
            if (a && it.status !== "awaiting") it = { ...it, status: "awaiting" }; // after a reload the snapshot only lists approvals
            const n = nodeFor(it);
            return (
              <div key={it.id + i} className={"step " + (n.step || lit)}>
                <span className={"node " + n.node} />
                {n.step === "open" && <span className="blade" />}
                <ToolCard t={it as ToolItem} />
                {a && !canRun && <div className="notice warn" style={{ marginTop: 6 }}>Waiting for {conv?.owner || "the chat's owner"} to approve this.</div>}
              </div>
            );
          })}
          {running && !pending.length && (
            <div className="step lit">
              <span className="node running" />
              <div className="thinking">Working…</div>
            </div>
          )}
          </div>}
          <div ref={endRef} />
        </div>

        {canRun && pending.length > 0 ? (
          <div className={"decision" + (pending[0].critical ? " critical" : "")}>
            <ApprovalCard key={pending[0].approval_id} a={pending[0]} more={pending.length - 1} onDecide={(d) => decide(pending[0], d)} />
            {/* Deny refuses this one command and the agent carries on; this ends the whole turn. */}
            <button className="btn ghost small decision-stop" onClick={() => wsRef.current?.send(JSON.stringify({ type: "stop" }))}>
              <Icon name="stop" size={13} /> Stop the agent
            </button>
          </div>
        ) : !canRun ? <div className="composer readonly">{!mine
          ? `This is ${conv?.owner || "someone else"}'s chat. You can read it; only they can use it.`
          : "Your account is view-only. Ask an admin for the operator role to run the agent."}</div> : <div className="composer">
          <div className={"composer-box" + (dragging ? " dropping" : "")}
            onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDragging(true); } }}
            onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false); }}
            onDrop={(e) => { if (e.dataTransfer.files.length) { e.preventDefault(); setDragging(false); addFiles(e.dataTransfer.files); } }}>
          <PendingFiles files={files} onRemove={removeFile} />
          <textarea
            aria-label="Message to the agent"
            placeholder={conv?.host_name ? `Ask about ${conv.host_name}…  (/help for commands)` : "Describe the problem…  (/connect <server> attaches one)"}
            value={input}
            rows={Math.min(8, Math.max(2, input.split("\n").length))}
            onChange={(e) => setInput(e.target.value)}
            onPaste={(e) => {
              if (e.clipboardData.files.length) {
                e.preventDefault(); // a pasted screenshot or copied file becomes an attachment
                addFiles(e.clipboardData.files);
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                submit();
              }
            }}
          />
          <div className="composer-bar">
            <input ref={fileInput} type="file" multiple accept={ACCEPT} hidden
              onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
            <button className="btn ghost small attach" title="Attach images, PDFs, Office or text files (or paste or drop them here)"
              aria-label="Attach files" onClick={() => fileInput.current?.click()}><Icon name="clip" size={15} /></button>
            <span className="muted small tnum">
              {tokens.in + tokens.out > 0 ? `${tokens.in.toLocaleString()} in · ${tokens.out.toLocaleString()} out tokens this session` : "Enter sends · Shift+Enter for a new line"}
            </span>
            <span className="grow" />
            {running ? (
              <button className="btn danger small" onClick={() => wsRef.current?.send(JSON.stringify({ type: "stop" }))}><Icon name="stop" size={13} /> Stop</button>
            ) : (
              <button className="btn primary small" disabled={!canSend} title={uploading ? "Waiting for files to finish uploading" : undefined} onClick={submit}>Send <Icon name="send" size={13} /></button>
            )}
          </div>
          </div>
        </div>}
      </div>
    </div>
  );
}
