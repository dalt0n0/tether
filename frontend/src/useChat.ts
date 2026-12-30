import { useCallback, useEffect, useRef, useState } from "react";
import { api, wsUrl } from "./api";
import type { FileRef } from "./components/Attachments";
import type { Approval, PreviewState, ToolItem } from "./components/ToolCard";

export type Item =
  | { kind: "user"; text: string; files?: FileRef[]; at?: number }
  | { kind: "assistant"; text: string; live?: boolean }
  | { kind: "notice"; text: string; error?: boolean }
  | ToolItem;

export interface Queued { id: number; text: string; files: FileRef[]; held: boolean }
export interface PlanStep { text: string; status: "todo" | "doing" | "done" }
export interface Outgoing { nonce: string; text: string; files: FileRef[] }

const COMPACTED = "Everything above is summarised for the model, which works from that summary and the messages below. It all stays here for you.";
const COMPACTING = "Summarising the earlier part";

/** Stored messages as steps on the line. notices: this turn's, each placed after the message it followed. */
export function itemsFromMessages(messages: any[], summaryAt = 0, notices: { text: string; error?: boolean; after: number }[] = []): Item[] {
  const items: Item[] = [];
  // A Map, not an object: tool ids come from the model, and an id such as __proto__ must stay a plain key.
  const byId = new Map<string, ToolItem>();
  const place = (from: number, to: number) => notices.filter((n) => n.after >= from && n.after < to)
    .forEach((n) => items.push({ kind: "notice", text: n.text, error: n.error }));
  for (const [i, m] of messages.entries()) {
    place(i, i + 1);
    if (summaryAt > 0 && i === summaryAt) items.push({ kind: "notice", text: COMPACTED });
    if (m.role === "user") {
      // One step per typed message: its files, then its text. A message sent while the agent worked sits in the
      // same stored message as the tool results it arrived with.
      let files: FileRef[] = [];
      for (const b of m.content as any[]) {
        if (b.type === "attachment") files.push(b);
        else if (b.type === "text" && b.text) { items.push({ kind: "user", text: b.text, files, at: b.at ?? m.created_at }); files = []; }
      }
      if (files.length) items.push({ kind: "user", text: "", files, at: m.created_at });
    }
    for (const b of m.content as any[]) {
      if (m.role === "user" && (b.type === "text" || b.type === "attachment")) continue;
      else if (b.type === "text" && b.text) items.push({ kind: "assistant", text: b.text });
      else if (b.type === "tool_use" || b.type === "server_tool_use") {
        const t: ToolItem = { kind: "tool", id: b.id, name: b.name, input: b.input, status: b.type === "tool_use" ? "next" : "done" };
        byId.set(String(b.id), t);
        items.push(t);
      } else if (b.type === "tool_result" && byId.has(String(b.tool_use_id))) {
        const t = byId.get(String(b.tool_use_id))!;
        t.result = typeof b.content === "string" ? b.content : JSON.stringify(b.content);
        t.status = "done";
        t.is_error = b.is_error;
        t.meta = m.meta?.tools?.[b.tool_use_id];
      } else if (b.type === "web_search_tool_result" && byId.has(String(b.tool_use_id))) {
        const r = Array.isArray(b.content) ? b.content.map((x: any) => `${x.title}\n${x.url}`).join("\n\n") : JSON.stringify(b.content);
        const t = byId.get(String(b.tool_use_id))!;
        t.result = r;
        if (Array.isArray(b.content) && b.content.length) t.meta = { provider_search: true, links: b.content.map((x: any) => ({ title: x?.title, url: x?.url })) };
      }
    }
  }
  if (summaryAt > 0 && summaryAt >= messages.length) items.push({ kind: "notice", text: COMPACTED });
  place(messages.length, Infinity);
  return items;
}

const withoutLive = (its: Item[]) => {
  let n = its.length;
  while (n && its[n - 1].kind === "assistant" && (its[n - 1] as any).live) n--;
  return its.slice(0, n);
};

// Messages this page has sent and the server has not confirmed yet, by chat. They outlive a dropped connection and
// a switch to another chat, and are sent again once the chat is connected; the server ignores one it already has.
const outbox = new Map<number, Outgoing[]>();

export function outgoing(text: string, files: FileRef[] = []): Outgoing {
  const nonce = Array.from(crypto.getRandomValues(new Uint8Array(12)), (b) => b.toString(16).padStart(2, "0")).join("");
  return { nonce, text, files };
}
export function putInOutbox(cid: number, m: Outgoing) {
  outbox.set(cid, [...(outbox.get(cid) || []), m]);
}

/** The live connection to one chat. The server owns the run: a snapshot gives everything as it is now, and the
 *  events after it continue from there, so a dropped connection or a second tab always ends up in the same place. */
export function useChat(cid: number | null, on: (ev: any) => void) {
  const [items, setItems] = useState<Item[]>([]);
  const [approvals, setApprovals] = useState<Record<string, Approval>>({});
  const [previews, setPreviews] = useState<Record<string, PreviewState>>({});
  const [running, setRunning] = useState(false);
  const [queue, setQueue] = useState<Queued[]>([]);
  const [plan, setPlan] = useState<PlanStep[]>([]);
  const [active, setActive] = useState<Record<string, number>>({}); // tool_use_id -> started, in this browser's clock (ms)
  const [liveModel, setLiveModel] = useState("");
  const [sending, setSending] = useState<Outgoing[]>([]);
  const [tokens, setTokens] = useState({ in: 0, cached: 0, out: 0 });
  const [link, setLink] = useState<"connecting" | "on" | "lost">("connecting");
  const ws = useRef<WebSocket | null>(null);
  const ready = useRef(false); // the snapshot has arrived, so messages can go straight out
  const cb = useRef(on);
  cb.current = on;

  const post = (m: Outgoing) => ws.current?.send(JSON.stringify({ type: "user_message", text: m.text, nonce: m.nonce, attachments: m.files.map((f) => f.id) }));
  const settle = (id: number, keep: (m: Outgoing) => boolean) => {
    const left = (outbox.get(id) || []).filter(keep);
    if (left.length) outbox.set(id, left);
    else outbox.delete(id);
    setSending(left);
    return left;
  };

  const handle = (id: number, ev: any) => {
    switch (ev.type) {
      case "snapshot": {
        const its = itemsFromMessages(ev.messages, ev.summary_count, ev.notices);
        const waiting = new Set((ev.pending_approvals || []).map((a: Approval) => a.tool_use_id));
        for (const t of its) if (t.kind === "tool" && t.status === "next") {
          t.status = waiting.has(t.id) ? "awaiting" : ev.active[t.id] !== undefined ? "running" : "next";
        }
        if (ev.live) its.push({ kind: "assistant", text: ev.live, live: true });
        setItems(its);
        setRunning(ev.running);
        setApprovals(Object.fromEntries((ev.pending_approvals || []).map((a: Approval) => [a.tool_use_id, a])));
        setPreviews(ev.previews || {});
        setQueue(ev.queue || []);
        setPlan(ev.plan || []);
        setActive(Object.fromEntries(Object.entries(ev.active || {}).map(([k, v]) => [k, Date.now() - (ev.now - (v as number)) * 1000])));
        setLiveModel(ev.model || "");
        setLink("on");
        ready.current = true;
        settle(id, (m) => !ev.accepted.includes(m.nonce)).forEach(post);
        break;
      }
      case "accepted":
        settle(id, (m) => m.nonce !== ev.nonce);
        break;
      case "user_message":
        setItems((its) => [...withoutLive(its), { kind: "user", text: ev.text, files: ev.files, at: ev.at }]);
        break;
      case "queue":
        setQueue(ev.queue);
        break;
      case "plan":
        setPlan(ev.plan);
        break;
      case "turn_start":
        setRunning(true);
        setPlan([]);
        break;
      case "turn_end":
        setRunning(false);
        setApprovals({});
        setPreviews({});
        setActive({});
        setLiveModel("");
        break;
      case "text_delta":
        setItems((its) => {
          const last = its[its.length - 1];
          if (last?.kind === "assistant" && last.live) return [...its.slice(0, -1), { ...last, text: last.text + ev.text }];
          return [...its, { kind: "assistant", text: ev.text, live: true }];
        });
        break;
      case "discard_live": // Auto set a reply aside to hand the step to the other model
        setItems(withoutLive);
        break;
      case "model_start":
        setLiveModel(ev.tier ? ev.model : "");
        break;
      case "compacted":
        setItems((its) => [...its.filter((x) => !(x.kind === "notice" && (x.text.startsWith(COMPACTING) || x.text === COMPACTED))),
          { kind: "notice", text: "The earlier part of this chat is now summarised for the model, which works from that summary and the recent messages. It all stays here for you." }]);
        break;
      case "preview_start":
        setPreviews((p) => ({ ...p, [ev.approval_id]: { loading: true } }));
        break;
      case "preview_result":
        setPreviews((p) => ({ ...p, [ev.approval_id]: { results: ev.results, error: ev.error, command: ev.command } }));
        break;
      case "assistant_message":
        setItems((its) => [...withoutLive(its), ...itemsFromMessages([{ role: "assistant", content: ev.content }])]);
        break;
      case "tool_start":
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id ? { ...t, status: "running", meta: { ...t.meta, target: ev.target } } : t)));
        break;
      case "tool_running":
        setActive({ [ev.tool_use_id]: Date.now() - (ev.now - ev.started) * 1000 });
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id ? { ...t, status: "running" } : t)));
        break;
      case "approval_request":
        setApprovals((a) => ({ ...a, [ev.tool_use_id]: ev }));
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id ? { ...t, status: "awaiting" } : t)));
        break;
      case "approval_resolved":
        setApprovals((a) => Object.fromEntries(Object.entries(a).filter(([, v]) => v.approval_id !== ev.approval_id)));
        setPreviews((p) => Object.fromEntries(Object.entries(p).filter(([k]) => k !== ev.approval_id)));
        break;
      case "tool_result":
        setActive({});
        setItems((its) => its.map((t) => (t.kind === "tool" && t.id === ev.tool_use_id
          ? { ...t, status: "done", result: ev.output, is_error: ev.is_error, meta: ev } : t)));
        break;
      case "usage":
        setTokens((t) => ({ in: t.in + (ev.input_tokens || 0), cached: t.cached + (ev.cached_tokens || 0), out: t.out + (ev.output_tokens || 0) }));
        break;
      case "notice":
        setItems((its) => [...its, { kind: "notice", text: ev.text }]);
        break;
      case "error": {
        const back = ev.nonce && (outbox.get(id) || []).find((m) => m.nonce === ev.nonce);
        setItems((its) => [...its, { kind: "notice", text: ev.message, error: true }]);
        if (back) { // refused: the message goes back to the message box, not away
          settle(id, (m) => m.nonce !== ev.nonce);
          cb.current({ type: "queue_returned", text: back.text, files: back.files });
        }
        break;
      }
    }
    cb.current(ev);
  };

  useEffect(() => {
    setItems([]);
    setApprovals({});
    setPreviews({});
    setRunning(false);
    setQueue([]);
    setPlan([]);
    setActive({});
    setLiveModel("");
    setTokens({ in: 0, cached: 0, out: 0 });
    setLink("connecting");
    ready.current = false;
    setSending(cid ? outbox.get(cid) || [] : []);
    if (!cid) return;
    let closed = false, wait = 1000, timer: ReturnType<typeof setTimeout>;
    const connect = () => {
      const s = new WebSocket(wsUrl(`/ws/conversations/${cid}`));
      ws.current = s;
      s.onmessage = (e) => { if (!closed) { wait = 1000; handle(cid, JSON.parse(e.data)); } };
      s.onclose = (e) => {
        if (closed) return;
        ready.current = false;
        setLink("lost");
        if (e.code === 4401) api("/api/me").catch(() => {}); // signed out: this brings up the sign-in page
        timer = setTimeout(connect, wait);
        wait = Math.min(wait * 2, 15000);
      };
    };
    connect();
    return () => {
      closed = true;
      ready.current = false;
      clearTimeout(timer);
      ws.current?.close();
    };
  }, [cid]);

  const send = useCallback((m: object) => {
    if (ready.current && ws.current?.readyState === WebSocket.OPEN) ws.current.send(JSON.stringify(m));
    else setItems((its) => [...its, { kind: "notice", text: "Not connected to Tether right now, so that didn't go through. Try again once it reconnects.", error: true }]);
  }, []);
  const say = useCallback((id: number, m: Outgoing) => {
    putInOutbox(id, m);
    setSending(outbox.get(id) || []);
    if (ready.current && ws.current?.readyState === WebSocket.OPEN) post(m);
  }, []);
  const note = useCallback((text: string, error = false) => setItems((its) => [...its, { kind: "notice", text, error }]), []);

  return { items, approvals, previews, running, queue, plan, active, liveModel, sending, tokens, link, send, say, note };
}
