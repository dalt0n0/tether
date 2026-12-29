import { Fragment, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, Conversation, Host, Mode } from "../api";
import ModelSelect, { lastModel } from "../components/ModelSelect";
import ToolCard, { Approval, ApprovalCard, nodeFor, purposeOf, ToolItem } from "../components/ToolCard";
import HostPicker from "../components/HostPicker";
import Menu from "../components/Menu";
import Icon from "../components/Icon";
import { ACCEPT, FileRef, forgetUpload, Pending, PendingFiles, SentFiles, uploadFile } from "../components/Attachments";
import { PlanPanel, QueueList } from "../components/Dock";
import { useChats } from "../chats";
import { useMe } from "../me";
import { type Item, type Outgoing, outgoing, putInOutbox, useChat } from "../useChat";

const MODE_INFO: Record<Mode, { label: string; hint: string }> = {
  approve: { label: "Approve", hint: "Changes wait for your approval; read-only commands run at once" },
  auto: { label: "Auto", hint: "Everything runs, except protected patterns" },
  readonly: { label: "Read-only", hint: "Anything that may change state is refused" },
};

// Unsent text and files stay with the chat they were written in, so a message can't be sent to the wrong one.
const drafts = new Map<number, { text: string; files: Pending[] }>();

// A new chat's choices, kept while you look at another page. The chat itself is made when its first message is sent.
interface Draft { host_ids: number[] | null; model?: string; connection_id?: number | null; mode: Mode | null; web_search: boolean; ticket: string }
const blank = (): Draft => ({ host_ids: null, mode: null, web_search: false, ticket: "" });
let keptDraft = blank();

/** Finished read-only steps, three or more in a row: shown as one line that opens. Changes, failures and charts
 *  always stay in view, and so does whatever is still going on. */
type Row = { at: number; item: Item } | { at: number; group: { at: number; item: ToolItem }[] };
function rows(items: Item[], running: boolean): Row[] {
  const out: Row[] = [];
  let quiet: { at: number; item: ToolItem }[] = [];
  const flush = (last: boolean) => {
    if (quiet.length > 2 && !(last && running)) out.push({ at: quiet[0].at, group: quiet });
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

const clock = (ts?: number) => {
  if (!ts) return "";
  const d = new Date(ts * 1000), today = d.toDateString() === new Date().toDateString();
  return d.toLocaleString(undefined, { ...(today ? {} : { month: "short", day: "numeric" }), hour: "2-digit", minute: "2-digit" });
};

export default function Chat() {
  const { can, me } = useMe();
  const { id } = useParams();
  const cid = id ? Number(id) : null;
  const nav = useNavigate();
  const { list, reload: loadConvs } = useChats();
  const [params, setParams] = useSearchParams();
  const [draftChat, setDraftChat] = useState<Draft>(keptDraft);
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
  const box = useRef<HTMLTextAreaElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  const stick = useRef(true);
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => { keptDraft = draftChat; }, [draftChat]);
  useEffect(() => {
    const load = () => api<Host[]>("/api/hosts").then(setHosts).catch(() => {});
    load();
    if (cid) return;
    const t = setInterval(load, 5000); // a server that connects while you're starting a chat shows up
    return () => clearInterval(t);
  }, [cid]);
  useEffect(() => { // Sessions > Troubleshoot: a new chat on that server
    const h = Number(params.get("host"));
    if (cid || !h) return;
    setDraftChat((d) => ({ ...d, host_ids: [h] }));
    setParams({}, { replace: true });
    box.current?.focus();
  }, [cid, params]);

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

  useEffect(() => {
    setNote(null);
    setOpened({});
    setAway(false);
    stick.current = true;
    setConv(null);
    if (!cid) {
      setTicketOpen(!!keptDraft.ticket);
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
    if (!stick.current) return;
    endRef.current?.scrollIntoView({ block: "end" });
    // A decision taller than the screen: start at its top, so the command is read before the buttons are reached.
    const view = scrollRef.current, card = view?.querySelector<HTMLElement>(".approval");
    if (view && card && card.offsetHeight > view.clientHeight) card.scrollIntoView({ block: "start" });
  }, [items, approvals, previews, sending, queue.length, plan]);

  const patch = async (fields: Partial<Conversation>) => {
    if (!conv) return;
    const c = await api(`/api/conversations/${conv.id}`, { method: "PATCH", body: fields });
    setConv({ ...conv, ...c, host_name: c.host_names?.[0] ?? hosts.find((h) => h.id === c.host_id)?.name });
    loadConvs();
  };
  // A new chat starts on the connected server when there is only one. With several, the person says which.
  const connected = hosts.filter((h) => h.connected);
  const hostIds = cid ? conv?.host_ids ?? (conv?.host_id ? [conv.host_id] : []) : draftChat.host_ids ?? (connected.length === 1 ? [connected[0].id] : []);
  const mode: Mode = (cid ? conv?.mode : draftChat.mode ?? hosts.find((h) => h.id === hostIds[0])?.default_mode) || "approve";
  const picked = cid ? { model: conv?.model, connection_id: conv?.connection_id } : draftChat.model ? draftChat : lastModel();
  const webSearch = !!(cid ? conv?.web_search : draftChat.web_search);
  const choose = (fields: Partial<Draft>) => (cid ? patch(fields as Partial<Conversation>) : setDraftChat((d) => ({ ...d, ...fields })));
  const setHosts_ = (ids: number[]) => choose({ host_ids: ids });
  const ticketText = cid ? ticket : draftChat.ticket;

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

  const startChat = async (first: Outgoing) => {
    const c = await api("/api/conversations", { body: {
      model: picked.model, connection_id: picked.connection_id, mode, host_ids: hostIds, web_search: webSearch, ticket: draftChat.ticket,
    } });
    keptDraft = blank();
    setDraftChat(keptDraft);
    putInOutbox(c.id, first); // sent as soon as the new chat is connected
    loadConvs();
    nav(`/chat/${c.id}`);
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
      await setHosts_(ids);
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
    if (cmd === "/mode" && ["approve", "auto", "readonly"].includes(arg)) return choose({ mode: arg as Mode });
    if (cmd === "/model" && arg) return choose({ model: arg });
    if (cmd === "/new" || cmd === "/clear") return nav("/chat");
    if (cmd === "/console" && conv?.host_id) return nav(`/console/${conv.host_id}`);
    if (cmd === "/help") {
      return notice("Commands: /connect <server> (adds it to this chat), /detach [server], /mode approve|auto|readonly, /model <id>, /ticket, /note (write the ticket note), /compact (summarise older messages), /export, /new, /console, /stop. Anything else goes to the agent.");
    }
    if (cmd === "/stop") return send({ type: "stop" });

    stick.current = true;
    if (cid) return chat.say(cid, outgoing(text, attached));
    try {
      await startChat(outgoing(text, attached));
    } catch (e: any) { // no chat was made: give the message back
      setInput(text);
      setFiles(attached.map((f) => ({ key: f.id, name: f.name, size: f.size, ref: f })));
      notice(`Couldn't start the chat: ${e.message}`, true);
    }
  };

  const decide = (a: Approval, d: any) => {
    stick.current = true; // follow what happens next
    send({ type: "approval", approval_id: a.approval_id, ...d });
  };

    const mine = !conv || conv.mine !== false;
  const canRun = can("operator") && mine;
  const pending = Object.values(approvals);
  // Where the energized path stops: the first step waiting on a person, else the end of the run.
  const firstWait = items.findIndex((x) => x.kind === "tool" && (approvals[x.id] || x.status === "awaiting"));
  const activeIdx = firstWait >= 0 ? firstWait : items.length;
  // The step each decision belongs to. Some models reuse ids, so it is the last step with that one.
  const cardAt = new Map<string, number>();
  items.forEach((x, i) => { if (x.kind === "tool" && approvals[x.id]) cardAt.set(x.id, i); });
  const names = conv?.host_names?.length ? conv.host_names : hostIds.map((h) => hosts.find((x) => x.id === h)?.name || "");
  const home = names.length === 1 ? names[0] : undefined;
  const title = conv?.title || list.find((c) => c.id === cid)?.title || (cid ? "" : "New chat");
  const decision = (a: Approval) => (
    <ApprovalCard key={a.approval_id} a={a} more={pending.length - 1} onDecide={(d) => decide(a, d)}
      preview={previews[a.approval_id]} onPreview={(command) => send({ type: "preview", approval_id: a.approval_id, command })} />
  );

  const step = (it: Item, i: number, lit: string) => {
    if (it.kind === "user")
      return (
        <div key={i} className={"step user-step" + lit}>
          <span className="node user" />
          <div className="who">{conv?.owner && !mine ? conv.owner : me?.display_name || me?.username || "You"}<span>{clock(it.at)}</span></div>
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
    const n = nodeFor(it), a = cardAt.get(it.id) === i ? approvals[it.id] : undefined;
    return (
      <div key={it.id + i} className={"step " + (n.step || lit)}>
        <span className={"node " + n.node} />
        {n.step === "open" && <span className="blade" />}
        {a && canRun ? decision(a) : <>
          <ToolCard t={it} home={home} since={active[it.id]} onStop={canRun && active[it.id] ? () => send({ type: "stop_command", tool_use_id: it.id }) : undefined} />
          {a && <div className="notice warn" style={{ marginTop: 6 }}>Waiting for {conv?.owner || "the chat's owner"} to approve this.</div>}
        </>}
      </div>
    );
  };

  return (
      <div className="chat">
        <header className="chat-head">
          <div className="head-main">
            <h1 className="chat-title">{title}{conv?.owner && !mine && <span className="owner"> · {conv.owner}'s chat</span>}</h1>
            <div className="head-row">
              <fieldset className="head-controls" disabled={!canRun || (!!cid && !conv)}>
                <HostPicker hosts={hosts} value={hostIds} onChange={setHosts_} />
                <ModelSelect value={picked.model || ""} connectionId={picked.connection_id} showDefault onChange={(m, c) => choose({ model: m, connection_id: c })} />
              </fieldset>
              <button className="btn small quiet" aria-expanded={ticketOpen} onClick={() => setTicketOpen(!ticketOpen)}
                title="Paste the ticket for this chat, and write the ticket note when you're done">
                <Icon name="ticket" size={14} /> {ticketText ? "Ticket" : <><span className="long">Add ticket</span><span className="short">Ticket</span></>}
              </button>
              {webSearch && <button className="btn small quiet" disabled={!canRun} onClick={() => choose({ web_search: false })} title="The agent may search the web in this chat. Click to turn it off.">
                <Icon name="globe" size={14} /> Web search on</button>}
              <Menu label={<>More <Icon name="chevron" size={12} className="chev-down" /></>} title="More for this chat" className="btn small quiet">{(close) => <>
                {!webSearch && <button className="menu-item" disabled={!canRun} onClick={() => { close(); choose({ web_search: true }); }}>
                  Turn on web search<span>Off by default: with it on, models tend to search on every reply</span></button>}
                {canRun && hosts.filter((h) => h.connected && hostIds.includes(h.id)).map((h) => (
                  <button key={h.id} className="menu-item" onClick={() => nav(`/console/${h.id}`)}>Open the console on {h.name}</button>))}
                <button className="menu-item" disabled={!conv || !items.length} onClick={() => { close(); exportChat(); }}>Export as PDF<span>Opens a print view of this chat</span></button>
                <button className="menu-item" disabled={!conv || running || items.length < 7 || !canRun} onClick={() => { close(); compact(); }}>
                  Compact<span>Summarises older messages for the agent. Happens by itself in long chats</span></button>
              </>}</Menu>
            </div>
          </div>
          <fieldset className="head-controls" disabled={!canRun || (!!cid && !conv)}>
            <div className="seg" role="group" aria-label="Approval mode">
              {(Object.keys(MODE_INFO) as Mode[]).map((m) => (
                <button key={m} aria-pressed={mode === m} title={MODE_INFO[m].hint} className={mode === m ? `on mode-${m}` : ""} onClick={() => choose({ mode: m })}>
                  {MODE_INFO[m].label}
                </button>
              ))}
            </div>
          </fieldset>
        </header>

        {ticketOpen && (!cid || conv) && (
          <div className="ticket-panel">
            <div className="ticket-row">
              <label className="ticket-field">
                <span className="label">Ticket</span>
                <textarea rows={Math.min(8, Math.max(3, ticketText.split("\n").length))} value={ticketText} readOnly={!canRun}
                  maxLength={20000} onChange={(e) => (cid ? setTicket(e.target.value) : choose({ ticket: e.target.value }))} onBlur={() => canRun && saveTicket(ticket)}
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
          // While a decision is open, "away" means it is out of sight, not that there is more below it.
          const card = el.querySelector(".approval")?.getBoundingClientRect(), view = el.getBoundingClientRect();
          setAway(card ? card.top > view.bottom - 120 || card.bottom < view.top + 40 : !stick.current);
        }}>
          {!items.length && (
            <div className="empty">
              <h2>What are we fixing?</h2>
              {canRun && (connected.length === 0 ? (
                <p>No servers are connected. <Link to="/sessions">Connect one</Link> with a single PowerShell command, or ask a question that doesn't need a server.</p>
              ) : <>
                <p>{connected.length === 1 ? "Describe the problem and the agent starts looking." : "Pick the server, then describe the problem."}</p>
                <div className="pick" role="group" aria-label="Server for this chat">
                  {connected.slice(0, 8).map((h) => {
                    const on = hostIds.includes(h.id);
                    return <button key={h.id} className="btn" aria-pressed={on} onClick={() => setHosts_(on ? hostIds.filter((x) => x !== h.id) : [...hostIds, h.id])}>
                      <Icon name={on ? "check" : "server"} size={14} /> {h.name}</button>;
                  })}
                  {connected.length > 8 && <span className="muted small">{connected.length - 8} more in the server menu above</span>}
                </div>
              </>)}
              <div className="suggestions">
                {["Why is the server slow right now?", "Check disk space and what is using it", "Which automatic services are stopped, and why?", "Summarise errors in the event logs from the last 24 hours"].map((s) => (
                  <button key={s} onClick={() => { setInput(s); box.current?.focus(); }}><Icon name="arrow" size={15} />{s}</button>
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
              const ms = r.group.reduce((t, g) => t + (g.item.meta?.duration_ms || 0), 0);
              const what = r.group.map((g) => purposeOf(g.item).replace(/\.$/, "")).filter(Boolean).join("; ");
              return (
                <Fragment key={key + i}>
                  <div className={"step group-step" + lit}>
                    <span className="node group" />
                    <button className="group-head" aria-expanded={open} onClick={() => setOpened((o) => ({ ...o, [key]: !open }))}>
                      <Icon name="chevron" size={13} className="chev" />
                      <span className="group-n">{r.group.length} read-only steps{ms > 0 && `, ${(ms / 1000).toFixed(1)} s`}</span>
                      {!open && what && <span className="group-what">{what}</span>}
                    </button>
                  </div>
                  {open && r.group.map((g) => step(g.item, g.at, lit))}
                </Fragment>
              );
            }
            return step(r.item, i, lit);
          })}
          {canRun && pending.filter((a) => !cardAt.has(a.tool_use_id)).map((a) => (
            <div key={a.approval_id} className="step open"><span className="node wait" /><span className="blade" />{decision(a)}</div>
          ))}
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
          {away && items.length > 0 && <button className={"btn small to-latest" + (canRun && pending.length ? " approve" : "")} onClick={() => {
            stick.current = true;
            (scrollRef.current?.querySelector(".approval") ?? endRef.current)?.scrollIntoView({ block: "nearest", behavior: "smooth" });
          }}><Icon name="arrow" size={13} /> {canRun && pending.length ? "Go to the decision" : "Latest"}</button>}
        </div>

        {chat.link === "lost" && <div className="link-lost" role="status"><span className="spin" /> Reconnecting to Tether. The agent keeps working, and this page catches up by itself.</div>}
        <PlanPanel key={`plan-${cid}`} plan={plan} running={running} deciding={canRun && pending.length > 0} />
        <QueueList queue={[...queue, ...(running ? sending.map((m, i) => ({ id: -1 - i, text: m.text, files: m.files, held: false })) : [])]}
          deciding={canRun && pending.length > 0} canRun={canRun}
          onEdit={(id) => send({ type: "queue_edit", id })} onRemove={(id) => send({ type: "queue_remove", id })}
          onSend={() => { stick.current = true; send({ type: "queue_send" }); }} />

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
            placeholder={pending.length ? "Message the agent (this doesn't approve anything)"
              : running ? "Message the agent (read after this step)"
              : names.filter(Boolean).length ? `Ask about ${names.join(", ")} (/help for commands)` : "Describe the problem (/help for commands)"}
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
            {/* Always in reach while the agent works, whatever is typed. It ends the turn; Deny and "Stop this command" don't. */}
            {running && <button className="btn danger small" onClick={() => send({ type: "stop" })}><Icon name="stop" size={13} /> Stop the agent</button>}
            {(!running || canSend) && (
              <button className="btn primary small" disabled={!canSend} title={uploading ? "Waiting for files to finish uploading" : undefined} onClick={submit}>Send <Icon name="send" size={13} /></button>
            )}
          </div>
          </div>
        </div>}
      </div>
  );
}
