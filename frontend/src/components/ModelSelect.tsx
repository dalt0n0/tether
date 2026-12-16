import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";
import Icon from "./Icon";

export interface ModelInfo {
  id: string;
  name: string;
  group: string;
  context: number;
}
export interface ConnectionModels {
  id: number;
  kind: string;
  label: string;
  kind_label: string;
  shared: boolean;
  models: ModelInfo[];
  error: string;
}

let cache: ConnectionModels[] | null = null;
const LAST = "tether-last-model";

/** The model and connection used most recently, for new chats. */
export function lastModel(): { model?: string; connection_id?: number } {
  try { return JSON.parse(localStorage.getItem(LAST) || "{}"); } catch { return {}; }
}

export function useModels() {
  const [conns, setConns] = useState<ConnectionModels[]>(cache || []);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(!!cache);
  const load = (refresh = false) =>
    api<{ connections: ConnectionModels[] }>(`/api/models${refresh ? "?refresh=true" : ""}`)
      .then((r) => {
        cache = r.connections;
        setConns(r.connections);
        setError("");
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoaded(true));
  useEffect(() => {
    if (!cache) load();
  }, []);
  return { conns, error, loaded, reload: () => load(true) };
}

export function clearModelCache() {
  cache = null;
}

const ALIASES = ["sonnet", "opus", "haiku"]; // Hatz resolves these to the newest Claude in each family

export default function ModelSelect({ value, connectionId, onChange }: {
  value: string;
  connectionId?: number | null;
  onChange: (model: string, connectionId: number | null) => void;
}) {
  const { conns, error, loaded, reload } = useModels();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const ql = q.toLowerCase();
  const active = conns.find((c) => c.id === connectionId) || conns[0];
  const current = active?.models.find((m) => m.id === value);
  const filtered = useMemo(() => conns.map((c) => ({
    ...c,
    aliases: c.kind === "hatz" ? ALIASES.filter((a) => !ql || a.includes(ql)) : [],
    models: c.models.filter((m) => !ql || `${m.id} ${m.name} ${m.group}`.toLowerCase().includes(ql)),
  })), [conns, ql]);
  const pick = (m: string, cid: number) => {
    localStorage.setItem(LAST, JSON.stringify({ model: m, connection_id: cid }));
    onChange(m, cid);
    setOpen(false);
    setQ("");
  };
  const multi = conns.length > 1;
  if (loaded && !conns.length) {
    return <span className="pill warn" title="Add a model provider under Settings (or ask an admin)">No model provider</span>;
  }
  return (
    <div className="dropdown" ref={ref}>
      <button className="btn select" onClick={() => setOpen(!open)} title={active ? `Model, via ${active.label}` : "Model"}>
        {current?.name || value}
        {multi && active && <span className="muted small"> · {active.label}</span>} <Icon name="chevron" size={12} className="chev-down" />
      </button>
      {open && (
        <div className="menu wide">
          <input autoFocus placeholder="Search models…" value={q} onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" || !q) return;
              const c = filtered.find((x) => x.models.length) || active;
              if (c) pick(c.models[0]?.id || q, c.id);
            }} />
          {error && <div className="error small">{error}</div>}
          <div className="menu-scroll">
            {filtered.map((c) => (
              <div key={c.id}>
                {multi && <div className="menu-conn">{c.label}<span className="muted"> · {c.kind_label}</span></div>}
                {c.error && <div className="error small">{c.error}</div>}
                {c.aliases.length > 0 && <>
                  <div className="menu-group">Aliases (newest Claude in each family)</div>
                  {c.aliases.map((a) => (
                    <div key={a} className={"menu-item" + (a === value && c.id === active?.id ? " sel" : "")} onClick={() => pick(a, c.id)}>{a}</div>
                  ))}
                </>}
                {Object.entries(c.models.reduce<Record<string, ModelInfo[]>>((g, m) => ((g[m.group || "Other"] ||= []).push(m), g), {}))
                  .map(([group, ms]) => (
                    <div key={group}>
                      <div className="menu-group">{group}</div>
                      {ms.map((m) => (
                        <div key={m.id} className={"menu-item" + (m.id === value && c.id === active?.id ? " sel" : "")} onClick={() => pick(m.id, c.id)}>
                          <div>{m.name}</div>
                          <div className="muted small">{m.id}{m.context ? ` · ${Math.round(m.context / 1000)}k context` : ""}</div>
                        </div>
                      ))}
                    </div>
                  ))}
              </div>
            ))}
          </div>
          <div className="menu-foot">
            <button className="btn ghost small" onClick={reload}>Refresh list</button>
          </div>
        </div>
      )}
    </div>
  );
}
