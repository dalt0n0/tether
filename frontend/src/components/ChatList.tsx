import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useActivity } from "../activity";
import { api, type Conversation } from "../api";
import { stateOf, useChats } from "../chats";
import { useMe } from "../me";
import Icon from "./Icon";

const servers = (c: Conversation) => {
  const n = c.host_names?.length ? c.host_names : c.host_name ? [c.host_name] : [];
  return n.length ? n[0] + (n.length > 1 ? ` +${n.length - 1}` : "") : "No server";
};

const minutes = (ms: number) => {
  const m = Math.floor(ms / 60_000);
  return m < 1 ? "just now" : m < 60 ? `waiting ${m} min` : `waiting ${Math.floor(m / 60)} h ${m % 60} min`;
};

function when(ts: number, today: number) {
  const d = new Date(ts * 1000);
  return ts * 1000 >= today ? d.toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" })
    : d.toLocaleDateString(undefined, { month: "short", day: "numeric" });
}

/** Your chats, on every page: the ones waiting for a decision first, then the ones at work, then the rest by day. */
export default function ChatList() {
  const { list, reload } = useChats();
  const activity = useActivity();
  const { can } = useMe();
  const nav = useNavigate();
  const cid = Number(useLocation().pathname.match(/^\/chat\/(\d+)/)?.[1]) || null;
  const [filter, setFilter] = useState("");
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 15_000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => setNow(Date.now()), [activity]);

  const q = filter.trim().toLowerCase();
  const shown = list.filter((c) => !q || `${c.title} ${(c.host_names || [c.host_name || ""]).join(" ")}`.toLowerCase().includes(q));
  const midnight = new Date(now).setHours(0, 0, 0, 0);
  const groups: { name: string; rows: Conversation[] }[] = [
    { name: "Needs you", rows: [] }, { name: "Working", rows: [] }, { name: "Today", rows: [] }, { name: "Yesterday", rows: [] }, { name: "Earlier", rows: [] },
  ];
  for (const c of shown) {
    const s = stateOf(c, activity), t = c.updated_at * 1000;
    groups[s === "waiting" ? 0 : s === "running" ? 1 : t >= midnight ? 2 : t >= midnight - 86_400_000 ? 3 : 4].rows.push(c);
  }
  groups[0].rows.sort((a, b) => (activity.chats[a.id]?.since ?? 0) - (activity.chats[b.id]?.since ?? 0)); // longest wait first

  const remove = async (c: Conversation) => {
    if (!confirm(`Delete "${c.title}"?\n\nThe whole conversation is removed and can't be recovered. The audit log keeps its commands.`)) return;
    await api(`/api/conversations/${c.id}`, { method: "DELETE" });
    if (c.id === cid) nav("/chat");
    reload();
  };

  const row = (c: Conversation, group: string) => {
    const live = activity.chats[c.id], failed = live?.state === "idle" && live.outcome === "failed", fresh = live?.state === "idle" && !failed;
    return (
      <li key={c.id} className="conv-row">
        <Link to={`/chat/${c.id}`} className={"conv" + (c.id === cid ? " active" : "")} aria-current={c.id === cid ? "page" : undefined} title={c.title}>
          <span className="conv-title">{c.title}</span>
          {group === "Needs you" && live?.ask && <span className="conv-ask">{live.ask}</span>}
          <span className="conv-meta">
            {group === "Working" && <span className="live-dot" />}
            {(failed || fresh) && <span className={"chat-mark " + (failed ? "bad" : "new")} />}
            <span>{servers(c)} · {group === "Needs you" ? (live?.since ? minutes(now - live.since) : "waiting")
              : group === "Working" ? "working" : failed ? "stopped with an error" : fresh ? "finished" : when(c.updated_at, midnight)}</span>
          </span>
        </Link>
        {can("operator") && <button className="conv-del" title="Delete chat" aria-label={`Delete chat: ${c.title}`} onClick={() => remove(c)}><Icon name="trash" size={14} /></button>}
      </li>
    );
  };

  return (
    <nav className="chat-list" aria-label="Chats">
      {(list.length > 6 || filter) && <input className="search" placeholder="Find a chat" aria-label="Find a chat" value={filter} onChange={(e) => setFilter(e.target.value)} />}
      <div className="conv-scroll">
        {groups.map((g) => g.rows.length > 0 && (
          <section key={g.name} className={"conv-group" + (g.name === "Needs you" ? " needs" : "")}>
            <h2>{g.name}{g.name === "Needs you" && <span>{g.rows.length}</span>}</h2>
            <ul>{g.rows.map((c) => row(c, g.name))}</ul>
          </section>
        ))}
        {!shown.length && <p className="conv-none">{q ? "No chat matches." : "Your chats appear here."}</p>}
      </div>
    </nav>
  );
}
