import { Fragment, useCallback, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Conversation, fmtTime, Host, Mode } from "../api";
import ModelSelect, { lastModel } from "../components/ModelSelect";
import ToolCard, { Approval, ApprovalCard, nodeFor, ToolItem } from "../components/ToolCard";
import HostPicker from "../components/HostPicker";
import Icon from "../components/Icon";
import { ACCEPT, FileRef, forgetUpload, Pending, PendingFiles, SentFiles, uploadFile } from "../components/Attachments";
import { PlanPanel, QueueList } from "../components/Dock";
import { type ChatActivity, useActivity } from "../activity";
import { useMe } from "../me";
import { type Item, type Outgoing, outgoing, putInOutbox, useChat } from "../useChat";

const MODE_INFO: Record<Mode, { label: string; hint: string }> = {
  approve: { label: "Approve", hint: "Changes wait for your approval; read-only commands run at once" },
  auto: { label: "Auto", hint: "Everything runs, except protected patterns" },
  readonly: { label: "Read-only", hint: "Anything that may change state is refused" },
};

// Unsent text and files stay with the chat they were written in, so a message can't be sent to the wrong one.
const drafts = new Map<number, { text: string; files: Pending[] }>();

/** Finished read-only steps, more than three in a row: shown as one line that opens. Changes, failures and charts
 *  always stay in view, and so does whatever is still going on. */
type Row = { at: number; item: Item } | { at: number; group: { at: number; item: ToolItem }[] };
function rows(items: Item[], running: boolean): Row[] {
  const out: Row[] = [];
  let quiet: { at: number; item: ToolItem }[] = [];
  const flush = (last: boolean) => {
    if (quiet.length > 3 && !(last && running)) out.push({ at: quiet[0].at, group: quiet });
    else out.push(...quiet);
    quiet = [];
  };
  items.forEach((item, at) => {
    if (item.kind === "tool" && item.name === "update_plan" && !item.is_error) return; // shown above the message box
    if (item.kind === "tool" && item.name !== "render_chart" && item.result !== undefined && !item.is_error
      && (item.meta?.risk === "read" || item.name === "web_search")) return void quiet.push({ at, item });
    flush(false);
    out.push({ at, item });
  });
  flush(true);
  return out;
}

/** What a chat is doing, in the list. */
function ChatMark({ c, live, ready }: { c: Conversation; live?: ChatActivity; ready: boolean }) {
  const state = live?.state ?? (ready ? undefined : c.waiting ? "waiting" : c.running ? "running" : undefined);
  if (state === "waiting") return <span className="chat-mark wait" title="Waiting for your approval" aria-label="Waiting for your approval" role="img" />;
  if (state === "running") return <span className="live-dot" title="Working" aria-label="Working" role="img" />;
  if (state === "idle") return <span className={"chat-mark " + (live?.outcome === "failed" ? "bad" : "new")} role="img"
    title={live?.outcome === "failed" ? "Stopped with an error" : "Finished"} aria-label={live?.outcome === "failed" ? "Stopped with an error" : "Finished"} />;
  return null;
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
  const [input, setInput] = useState("");
  const [files, setFiles] = useState<Pending[]>([]);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const [opened, setOpened] = useState<Record<string, boolean>>({}); // step groups the person opened
  const [away, setAway] = useState(false); // scrolled up from the newest step
  const [ticketOpen, setTicketOpen] = useState(false);
  const [ticket, setTicket] = useState("");
  const [note, setNote] = useState<{ loading?: boolean; text?: string; error?: string; model?: string } | null>(null);
  const [filter, setFilter] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const scrollRef = useRef<HTMLDivElement>(null);

  const loadConvs = useCallback(() => api<Conversation[]>("/api/conversations").then(setConvs), []);
  useEffect(() => {
    loadConvs();
    api<Host[]>("/api/hosts").then(setHosts);
  }, [loadConvs]);

  const chat = useChat(cid, (ev) => {
    if (ev.type === "title") { setConv((c) => (c ? { ...c, title: ev.title } : c)); loadConvs(); }
    else if (ev.type === "turn_end") loadConvs();
    else if (ev.type === "compacted") setConv((c) => (c ? { ...c, summary_count: ev.upto } : c));
    else if (ev.type === "conversation_updated") {
      setConv((c) => (c ? { ...c, ...ev, ...(ev.host_names ? { host_name: ev.host_names[0] ?? null } : {}) } : c));
      if (typeof ev.ticket === "string") setTicket(ev.ticket);
    } else if (ev.type === "queue_returned") {
      // Taken back to change, or refused: into the message box, ahead of anything already typed there.
      setInput((t) => [ev.text, t].filter((x: string) => x.trim()).join("\n\n"));
      setFiles((fs) => [...(ev.files || []).map((f: FileRef) => ({ key: f.id, name: f.name, size: f.size, ref: f })), ...fs]);
      box.current?.focus();
    }
  });
  const { items, approvals, previews, running, queue, plan, active, liveModel, sending, tokens, send, note: notice } = chat;
  const activity = useActivity();

  useEffect(() => {
    setNote(null);
    setOpened({});
    setAway(false);
    stick.current = true;
    loadConvs();
    if (!cid) {
      setConv(null);
      return;
    }
    let gone = false;
    const initial = sessionStorage.getItem(`hz-initial-${cid}`); // set by the Ctrl+K command bar
    if (initial) {
      sessionStorage.removeItem(`hz-initial-${cid}`);
      chat.say(cid, outgoing(initial));
    }
    api(`/api/conversations/${cid}?messages=false`).then((c) => {
      if (gone) return;
      setConv(c);
      setTicket(c.ticket || "");
      setTicketOpen(!!c.ticket);
    }).catch(() => { if (!gone) nav("/chat"); });
    return () => { gone = true; };
  }, [cid]);

  const draft = useRef({ text: input, files });
  draft.current = { text: input, files };
  useEffect(() => {
    const kept = drafts.get(cid ?? 0);
    setInput(kept?.text || "");
    setFiles(kept?.files || []);
    return () => { drafts.set(cid ?? 0, draft.current); };
  }, [cid]);

  useEffect(() => {
    if (stick.current) endRef.current?.scrollIntoView({ block: "end" });
  }, [items, approvals, sending, queue.length, plan]);

  const patch = async (fields: Partial<Conversation>) => {
    if (!conv) return;
    const c = await api(`/api/conversations/${conv.id}`, { method: "PATCH", body: fields });
    setConv({ ...conv, ...c, host_name: c.host_names?.[0] ?? hosts.find((h) => h.id === c.host_id)?.name });
    loadConvs();
  };
  const hostIds = conv?.host_ids ?? (conv?.host_id ? [conv.host_id] : []);
  const setHosts_ = (ids: number[]) => (conv ? patch({ host_ids: ids }) : newChat({ host_ids: ids }));

  const saveTicket = async (text: string) => {
    if (conv && text !== (conv.ticket || "")) await patch({ ticket: text });
  };
  const writeNote = async () => {
    if (!conv) return;
    await saveTicket(ticket);
    setNote({ loading: true });
    try {
      const r = await api<{ note: string; model: string }>(`/api/conversations/${conv.id}/ticket-note`, { method: "POST" });
      localStorage.setItem(`tether-note-${conv.id}`, r.note); // the print view can include it
      setNote({ text: r.note, model: r.model });
    } catch (e: any) {
      setNote({ error: e.message });
    }
  };
  const exportChat = () => conv && window.open(`/chat/${conv.id}/print`, "_blank");
  const compact = () => send({ type: "compact" });

  const newChat = async (opts: Partial<Conversation> = {}, first?: Outgoing) => {
    // Start from this chat's choices if it's ours, else from the model last picked.
    const base = conv && conv.mine !== false
      ? { model: conv.model, mode: conv.mode, host_ids: hostIds, connection_id: conv.connection_id }
      : lastModel();
    const c = await api("/api/conversations", { body: { ...base, ...opts } });
    if (first) putInOutbox(c.id, first); // sent as soon as the new chat is connected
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
  const canSend = (!!input.trim() || ready.length > 0) && !uploading;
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
      if (!h) return notice(`No server named "${arg}". Servers appear under Sessions after they connect.`, true);
      const ids = hostIds.includes(h.id) ? hostIds : [...hostIds, h.id];
      if (conv) await patch({ host_ids: ids });
      else await newChat({ host_ids: ids });
      return notice(ids.length > 1 ? `Attached ${h.name} (${ids.length} servers in this chat).` : `Attached ${h.name}.`);
    }
    if (cmd === "/detach") {
      const h = arg ? hosts.find((x) => x.name.toLowerCase() === arg.toLowerCase()) : null;
      if (arg && !h) return notice(`No server named "${arg}" in this chat.`, true);
      return setHosts_(h ? hostIds.filter((x) => x !== h.id) : []);
    }
    if (cmd === "/compact") return compact();
    if (cmd === "/note") { setTicketOpen(true); return writeNote(); }
    if (cmd === "/ticket") return setTicketOpen(true);
    if (cmd === "/export") return exportChat();
    if (cmd === "/mode" && ["approve", "auto", "readonly"].includes(arg)) return patch({ mode: arg as Mode });
    if (cmd === "/model" && arg) return patch({ model: arg });
    if (cmd === "/new" || cmd === "/clear") return newChat();
    if (cmd === "/console" && conv?.host_id) return nav(`/console/${conv.host_id}`);
    if (cmd === "/help") {
      return notice("Commands: /connect <server> (adds it to this chat), /detach [server], /mode approve|auto|readonly, /model <id>, /ticket, /note (write the ticket note), /compact (summarise older messages), /export, /new, /console, /stop. Anything else goes to the agent.");
    }
    if (cmd === "/stop") return send({ type: "stop" });

    stick.current = true;
    if (cid) return chat.say(cid, outgoing(text, attached));
    try {
      await newChat({}, outgoing(text, attached));
    } catch (e: any) { // no chat was made: give the message back
      setInput(text);
      setFiles(attached.map((f) => ({ key: f.id, name: f.name, size: f.size, ref: f })));
      notice(`Couldn't start the chat: ${e.message}`, true);
    }
  };

  const decide = (a: Approval, d: any) => {
    send({ type: "approval", approval_id: a.approval_id, ...d });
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
  const shown = convs.filter((c) => !filter || `${c.title} ${(c.host_names || [c.host_name || ""]).join(" ")}`.toLowerCase().includes(filter.toLowerCase()));
  const hostLabel = (c: Conversation) => {
    const n = c.host_names?.length ? c.host_names : c.host_name ? [c.host_name] : [];
    return n.length ? `${n[0]}${n.length > 1 ? ` +${n.length - 1}` : ""} · ` : "";
  };
  const pending = Object.values(approvals);
  // Where the energized path stops: the first step waiting on a person, else the end of the run.
  const firstWait = items.findIndex((x) => x.kind === "tool" && (approvals[x.id] || x.status === "awaiting"));
  const activeIdx = firstWait >= 0 ? firstWait : items.length;

  const step = (it: Item, i: number, lit: string) => {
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
    const n = nodeFor(it), a = approvals[it.id];
    return (
      <div key={it.id + i} className={"step " + (n.step || lit)}>
        <span className={"node " + n.node} />
        {n.step === "open" && <span className="blade" />}
        <ToolCard t={it} since={active[it.id]} onStop={canRun && active[it.id] ? () => send({ type: "stop_command", tool_use_id: it.id }) : undefined} />
        {a && !canRun && <div className="notice warn" style={{ marginTop: 6 }}>Waiting for {conv?.owner || "the chat's owner"} to approve this.</div>}
      </div>
    );
  };

  return (
    <div className={"chat-layout" + (listOpen ? " list-open" : "")}>
      <div className="conv-list">
        {can("operator") && <button className="btn full" onClick={() => { setListOpen(false); newChat({ host_ids: [] }); }}><Icon name="plus" size={15} /> New chat</button>}
        <input className="search" placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <div className="conv-scroll">
          {shown.map((c) => (
            <div key={c.id} className="conv-row">
              <Link to={`/chat/${c.id}`} className={"conv" + (c.id === cid ? " active" : "")} onClick={() => setListOpen(false)}>
                <div className="conv-title">
                  <ChatMark c={c} live={activity.chats[c.id]} ready={activity.ready} />
                  {c.title}
                </div>
                <div className="muted small">
                  {hostLabel(c)}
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
            <span className="label">{hostIds.length > 1 ? "Servers" : "Server"}</span>
            <HostPicker hosts={hosts} value={hostIds} onChange={setHosts_} />
          </div>
          <div className="f">
            <span className="label">Model</span>
            <ModelSelect value={conv ? conv.model : lastModel().model || ""} connectionId={conv ? conv.connection_id : lastModel().connection_id}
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
            <button className="btn small" aria-pressed={ticketOpen} disabled={!conv} onClick={() => setTicketOpen(!ticketOpen)}
              title="Paste the ticket for this chat, and write the ticket note when you're done">
              <Icon name="ticket" size={14} /><span className="btn-text"> Ticket</span>
            </button>
            <button className="btn small" disabled={!conv || !items.length} onClick={exportChat} title="Open a print view of this chat: save it as a PDF from there">
              <Icon name="print" size={14} /><span className="btn-text"> Export</span>
            </button>
            {conv?.host_id && canRun && <Link className="btn small" to={`/console/${conv.host_id}`} title="Open the PowerShell console on this server" aria-label="Console"><Icon name="console" size={14} /><span className="btn-text"> Console</span></Link>}
          </div>
        </div>

        {ticketOpen && conv && (
          <div className="ticket-panel">
            <div className="ticket-row">
              <label className="ticket-field">
                <span className="label">Ticket</span>
                <textarea rows={Math.min(8, Math.max(3, ticket.split("\n").length))} value={ticket} readOnly={!canRun}
                  maxLength={20000} onChange={(e) => setTicket(e.target.value)} onBlur={() => canRun && saveTicket(ticket)}
                  placeholder="Paste the ticket here: the client's description, notes, earlier updates. The agent reads it as background." />
              </label>
              <div className="ticket-actions">
                <button className="btn primary small" disabled={!items.length || note?.loading || !can("operator")} onClick={writeNote}
                  title="Summarise what was found and done in this chat as an internal ticket note">
                  {note?.loading ? "Writing…" : "Write ticket note"}
                </button>
                <button className="btn ghost small" onClick={() => setTicketOpen(false)}>Hide</button>
              </div>
            </div>
            {note && !note.loading && (
              <div className="ticket-note">
                {note.error ? <div className="error small">{note.error}</div> : <>
                  <div className="row gap">
                    <span className="label">Ticket note</span>
                    <span className="muted small">by {note.model}: check it before you paste it</span>
                    <span className="grow" />
                    <button className="btn small" onClick={() => navigator.clipboard.writeText(note.text || "")}><Icon name="copy" size={13} /> Copy</button>
                    <button className="btn ghost small" onClick={() => setNote(null)} aria-label="Close the note"><Icon name="x" size={13} /></button>
                  </div>
                  <textarea className="note-text" value={note.text} rows={Math.min(18, (note.text || "").split("\n").length + 1)}
                    onChange={(e) => setNote({ ...note, text: e.target.value })} />
                </>}
              </div>
            )}
          </div>
        )}

        <div className="messages" ref={scrollRef} onScroll={(e) => {
          const el = e.currentTarget;
          stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80;
          setAway(!stick.current);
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
          {rows(items, running).map((r) => {
            const i = r.at;
            const lit = (running || pending.length > 0) && i < activeIdx ? " lit" : "";
            if ("group" in r) {
              const key = r.group[0].item.id, open = !!opened[key];
              return (
                <Fragment key={key + i}>
                  <div className={"step group-step" + lit}>
                    <span className="node group" />
                    <button className="group-head" aria-expanded={open} onClick={() => setOpened((o) => ({ ...o, [key]: !open }))}>
                      <Icon name="chevron" size={13} className="chev" />{r.group.length} read-only steps
                    </button>
                  </div>
                  {open && r.group.map((g) => step(g.item, g.at, lit))}
                </Fragment>
              );
            }
            return step(r.item, i, lit);
          })}
          {!running && sending.map((m) => (
            <div key={m.nonce} className="step user-step unsent">
              <span className="node user" />
              <div className="who">{me?.display_name || me?.username || "You"}<span className="state">{chat.link === "lost" ? "Not sent yet: reconnecting" : "Sending"}</span></div>
              <SentFiles files={m.files} />
              {m.text && <div className="msg user">{m.text}</div>}
            </div>
          ))}
          {running && !pending.length && !Object.keys(active).length && !(items[items.length - 1] as any)?.live && (
            <div className="step lit">
              <span className="node running" />
              <div className="thinking">Working…{liveModel && <span className="muted"> · Tether Auto: {liveModel}</span>}</div>
            </div>
          )}
          </div>}
          <div ref={endRef} />
          {away && items.length > 0 && <button className="btn small to-latest" onClick={() => {
            stick.current = true;
            endRef.current?.scrollIntoView({ block: "end", behavior: "smooth" });
          }}><Icon name="arrow" size={13} /> Latest</button>}
        </div>

        {chat.link === "lost" && <div className="link-lost" role="status"><span className="spin" /> Reconnecting to Tether. The agent keeps working, and this page catches up by itself.</div>}
        <PlanPanel key={`plan-${cid}`} plan={plan} running={running} deciding={canRun && pending.length > 0} />
        <QueueList queue={[...queue, ...(running ? sending.map((m, i) => ({ id: -1 - i, text: m.text, files: m.files, held: false })) : [])]}
          deciding={canRun && pending.length > 0} canRun={canRun}
          onEdit={(id) => send({ type: "queue_edit", id })} onRemove={(id) => send({ type: "queue_remove", id })}
          onSend={() => { stick.current = true; send({ type: "queue_send" }); }} />

        {canRun && pending.length > 0 && (
          <div className={"decision" + (pending[0].critical ? " critical" : "")}>
            <ApprovalCard key={pending[0].approval_id} a={pending[0]} more={pending.length - 1} onDecide={(d) => decide(pending[0], d)}
              preview={previews[pending[0].approval_id]}
              onPreview={(command) => send({ type: "preview", approval_id: pending[0].approval_id, command })} />
          </div>
        )}
        {!canRun ? <div className="composer readonly">{!mine
          ? `This is ${conv?.owner || "someone else"}'s chat. You can read it; only they can use it.`
          : "Your account is view-only. Ask an admin for the operator role to run the agent."}</div> : <div className="composer">
          <div className={"composer-box" + (dragging ? " dropping" : "")}
            onDragOver={(e) => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); setDragging(true); } }}
            onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node)) setDragging(false); }}
            onDrop={(e) => { if (e.dataTransfer.files.length) { e.preventDefault(); setDragging(false); addFiles(e.dataTransfer.files); } }}>
          <PendingFiles files={files} onRemove={removeFile} />
          <textarea
            ref={box}
            aria-label="Message to the agent"
            placeholder={pending.length ? "Message the agent (not an approval)"
              : running ? "Message the agent (read after this step)"
              : hostIds.length > 1 ? `Ask about ${conv?.host_names?.join(", ")}…  (/help for commands)`
              : conv?.host_name ? `Ask about ${conv.host_name}…  (/help for commands)` : "Describe the problem…  (/connect <server> attaches one)"}
            value={input}
            rows={Math.min(8, Math.max(running ? 1 : 2, input.split("\n").length))}
            onChange={(e) => setInput(e.target.value)}
            onPaste={(e) => {
              if (e.clipboardData.files.length) {
                e.preventDefault(); // a pasted screenshot or copied file becomes an attachment
                addFiles(e.clipboardData.files);
              }
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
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
              {tokens.in + tokens.out > 0 ? `${tokens.in.toLocaleString()} in${tokens.cached ? ` (${Math.round(100 * tokens.cached / tokens.in)}% cached)` : ""} · ${tokens.out.toLocaleString()} out tokens this session` : "Enter sends · Shift+Enter for a new line"}
            </span>
            <span className="grow" />
            {!running && items.length > 6 && <button className="btn ghost small" onClick={compact}
              title="Summarise the older messages so the model keeps the thread in a long chat (/compact). This happens by itself near the context limit.">
              <Icon name="compact" size={13} /><span className="btn-text"> Compact</span></button>}
            {/* Always in reach while the agent works, whatever is typed. It ends the turn; Deny and "Stop this command" don't. */}
            {running && <button className="btn danger small" onClick={() => send({ type: "stop" })}><Icon name="stop" size={13} /> Stop the agent</button>}
            {(!running || canSend) && (
              <button className="btn primary small" disabled={!canSend} title={uploading ? "Waiting for files to finish uploading" : undefined} onClick={submit}>Send <Icon name="send" size={13} /></button>
            )}
          </div>
          </div>
        </div>}
      </div>
    </div>
  );
}
