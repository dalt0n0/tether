import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { wsUrl } from "./api";

export interface ChatActivity { state: "running" | "waiting" | "idle"; title: string; outcome?: "done" | "failed" | "stopped";
  since?: number; ask?: string } // waiting: since when (this browser's clock, ms), and what the agent wants to do
interface Activity { ready: boolean; chats: Record<number, ChatActivity> }

/** What your chats are doing right now. An idle entry is one that ended while you were elsewhere. */
export const ActivityContext = createContext<Activity>({ ready: false, chats: {} });
export const useActivity = () => useContext(ActivityContext);

const ON = "tether-alerts", SEEN = "tether-seen";
const LONG = 20; // seconds: an answer that came quicker than this isn't worth an alert

export const alertsPossible = () => typeof Notification !== "undefined" && window.isSecureContext;
export const alertsOn = () => alertsPossible() && Notification.permission === "granted" && localStorage.getItem(ON) === "1";
export const setAlerts = (on: boolean) => (on ? localStorage.setItem(ON, "1") : localStorage.removeItem(ON));

// The server says when an approval was asked by its own clock; keep it by this one.
const local = (c: any): ChatActivity => (c.since ? { ...c, since: Date.now() - (c.now - c.since) * 1000 } : c);
const looking = (id: number) => document.visibilityState === "visible" && document.hasFocus() && location.pathname === `/chat/${id}`;

function alertFor(id: number, title: string, body: string, open: () => void) {
  // Another tab may have this chat in front: it leaves a mark, so this one stays quiet.
  setTimeout(() => {
    const [seen, at] = (localStorage.getItem(SEEN) || "").split(":").map(Number);
    if (!alertsOn() || (seen === id && Date.now() - at < 4000)) return;
    try {
      const n = new Notification(title, { body, tag: `tether-chat-${id}` });
      n.onclick = () => { window.focus(); open(); n.close(); };
    } catch { /* phones only allow alerts from an installed app */ }
  }, 300);
}

/** Follows your chats from any page: the marks in the chat list, the tab title, and desktop alerts if you turned
 *  them on. Everything stays between this browser and Tether; no notification service is involved. */
export function useActivityFeed(enabled: boolean): Activity {
  const [feed, setFeed] = useState<Activity>({ ready: false, chats: {} });
  const nav = useNavigate();
  const loc = useLocation();
  const go = useRef(nav);
  go.current = nav;

  const seen = useCallback(() => {
    const id = Number(location.pathname.match(/^\/chat\/(\d+)$/)?.[1]);
    if (!id || !looking(id)) return;
    setFeed((f) => {
      if (f.chats[id]?.state !== "idle") return f;
      const { [id]: _, ...rest } = f.chats;
      return { ...f, chats: rest };
    });
  }, []);
  useEffect(seen, [loc.pathname, seen]);

  useEffect(() => {
    if (!enabled) return;
    let closed = false, wait = 1000, timer: ReturnType<typeof setTimeout>, ws: WebSocket;
    const handle = (ev: any) => {
      if (ev.type === "activity") {
        setFeed((f) => ({
          ready: true,
          chats: { ...Object.fromEntries(Object.entries(f.chats).filter(([, c]) => c.state === "idle")), ...Object.fromEntries(ev.chats.map((c: any) => [c.id, local(c)])) },
        }));
        return;
      }
      if (ev.type !== "chat") return;
      const here = looking(ev.id);
      setFeed((f) => {
        const { [ev.id]: _, ...rest } = f.chats;
        return { ...f, chats: ev.state === "idle" && (here || ev.outcome === "stopped") ? rest : { ...rest, [ev.id]: local(ev) } };
      });
      if (here) localStorage.setItem(SEEN, `${ev.id}:${Date.now()}`);
      else {
        const open = () => go.current(`/chat/${ev.id}`);
        if (ev.state === "waiting") alertFor(ev.id, "Approval needed", ev.title, open);
        else if (ev.outcome === "failed") alertFor(ev.id, "The agent hit an error", ev.title, open);
        else if (ev.outcome === "done" && ev.seconds >= LONG) alertFor(ev.id, "The agent has finished", ev.title, open);
      }
    };
    const connect = () => {
      ws = new WebSocket(wsUrl("/ws/activity"));
      ws.onmessage = (e) => { if (!closed) { wait = 1000; handle(JSON.parse(e.data)); } };
      ws.onclose = () => {
        if (closed) return;
        setFeed((f) => ({ ...f, ready: false }));
        timer = setTimeout(connect, wait);
        wait = Math.min(wait * 2, 30000);
      };
    };
    connect();
    window.addEventListener("focus", seen);
    document.addEventListener("visibilitychange", seen);
    return () => {
      closed = true;
      clearTimeout(timer);
      ws.close();
      window.removeEventListener("focus", seen);
      document.removeEventListener("visibilitychange", seen);
    };
  }, [enabled, seen]);

  const list = Object.values(feed.chats);
  const waiting = list.filter((c) => c.state === "waiting").length, ended = list.length > 0 && list.every((c) => c.state === "idle");
  const printing = /\/print$/.test(loc.pathname);
  useEffect(() => {
    if (!printing) document.title = waiting ? `(${waiting}) Approval needed · Tether` : ended ? "Finished · Tether" : "Tether";
  }, [waiting, ended, printing]);
  return feed;
}
