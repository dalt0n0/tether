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

export interface AutoInfo { id: string; fast: string; strong: string }
export const AUTO = "tether:auto";

let cache: ConnectionModels[] | null = null;
let autoCache: AutoInfo | null = null;
const LAST = "tether-last-model";

/** The model and connection used most recently, for new chats. */
export function lastModel(): { model?: string; connection_id?: number } {
  try { return JSON.parse(localStorage.getItem(LAST) || "{}"); } catch { return {}; }
}

export function useModels() {
  const [conns, setConns] = useState<ConnectionModels[]>(cache || []);
  const [auto, setAuto] = useState<AutoInfo | null>(autoCache);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(!!cache);
  const load = (refresh = false) =>
    api<{ connections: ConnectionModels[]; auto: AutoInfo | null }>(`/api/models${refresh ? "?refresh=true" : ""}`)
      .then((r) => {
        cache = r.connections;
        autoCache = r.auto;
        setConns(r.connections);
        setAuto(r.auto);
        setError("");
      })
      .catch((e) => setError(e.message))
      .finally(() => setLoaded(true));
  useEffect(() => {
    if (!cache) load();
  }, []);
  return { conns, auto, error, loaded, reload: () => load(true) };
}

export function clearModelCache() {
  cache = null;
}

const ALIASES = ["sonnet", "opus", "haiku"]; // Hatz resolves these to the newest Claude in each family

export default function ModelSelect({ value, connectionId, onChange, sharedOnly = false, allowAuto = true }: {
  value: string;
  connectionId?: number | null;
  onChange: (model: string, connectionId: number | null) => void;
  sharedOnly?: boolean; // admin settings that apply to everyone pick from shared connections
  allowAuto?: boolean;
}) {
  const all = useModels();
  const { error, loaded, reload } = all;
  const conns = sharedOnly ? all.conns.filter((c) => c.shared) : all.conns;
  const auto = allowAuto && !sharedOnly ? all.auto : null;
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
  const isAuto = value === AUTO;
  const pick = (m: string, cid: number | null) => {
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
      <button className="btn select" onClick={() => setOpen(!open)}
        title={isAuto ? (auto ? `Auto: ${auto.fast} for quick questions, ${auto.strong} for diagnosis and changes` : "Auto isn't set up any more: pick a model")
          : active ? `Model, via ${active.label}` : "Model"}>
        {isAuto ? <><Icon name="auto" size={13} /> Auto</> : current?.name || value}
        {multi && active && !isAuto && <span className="muted small"> · {active.label}</span>} <Icon name="chevron" size={12} className="chev-down" />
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
            {auto && (!ql || "auto".includes(ql)) && (
              <div className={"menu-item auto-item" + (isAuto ? " sel" : "")} onClick={() => pick(AUTO, null)}>
                <div><Icon name="auto" size={13} /> Auto</div>
                <div className="muted small">{auto.fast} for quick questions; {auto.strong} for diagnosis, failures and changes</div>
              </div>
            )}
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
