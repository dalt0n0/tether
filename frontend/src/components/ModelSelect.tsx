import { useEffect, useMemo, useRef, useState } from "react";
import { api, Model } from "../api";

let cache: Model[] | null = null;

export function useModels() {
  const [models, setModels] = useState<Model[]>(cache || []);
  const [error, setError] = useState("");
  const load = (refresh = false) =>
    api<{ models: Model[] }>(`/api/models${refresh ? "?refresh=true" : ""}`)
      .then((r) => {
        cache = r.models;
        setModels(r.models);
        setError("");
      })
      .catch((e) => setError(e.message));
  useEffect(() => {
    if (!cache) load();
  }, []);
  return { models, error, reload: () => load(true) };
}

export default function ModelSelect({ value, onChange }: { value: string; onChange: (m: string) => void }) {
  const { models, error, reload } = useModels();
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener("mousedown", h);
    return () => document.removeEventListener("mousedown", h);
  }, []);
  const groups = useMemo(() => {
    const ql = q.toLowerCase();
    const list = models.filter((m) => !ql || `${m.name} ${m.display_name} ${m.developer}`.toLowerCase().includes(ql));
    const g: Record<string, Model[]> = {};
    list.forEach((m) => (g[m.developer || "Other"] ||= []).push(m));
    return g;
  }, [models, q]);
  const current = models.find((m) => m.name === value);
  const aliases = ["sonnet", "opus", "haiku"].filter((a) => !q || a.includes(q.toLowerCase()));
  const pick = (m: string) => {
    onChange(m);
    setOpen(false);
    setQ("");
  };
  return (
    <div className="dropdown" ref={ref}>
      <button className="btn select" onClick={() => setOpen(!open)} title="Model">
        <span className="dot" /> {current?.display_name || value} <span className="muted">▾</span>
      </button>
      {open && (
        <div className="menu wide">
          <input autoFocus placeholder="Search models…" value={q} onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && q && pick(Object.values(groups)[0]?.[0]?.name || q)} />
          {error && <div className="error small">{error}</div>}
          <div className="menu-scroll">
            {aliases.length > 0 && (
              <>
                <div className="menu-group">Aliases (latest Claude in family)</div>
                {aliases.map((a) => (
                  <div key={a} className={"menu-item" + (a === value ? " sel" : "")} onClick={() => pick(a)}>
                    {a}
                  </div>
                ))}
              </>
            )}
            {Object.entries(groups).map(([dev, ms]) => (
              <div key={dev}>
                <div className="menu-group">{dev}</div>
                {ms.map((m) => (
                  <div key={m.name} className={"menu-item" + (m.name === value ? " sel" : "")} onClick={() => pick(m.name)}>
                    <div>{m.display_name || m.name}</div>
                    <div className="muted small">
                      {m.name}
                      {m.max_tokens ? ` · ${Math.round(m.max_tokens / 1000)}k ctx` : ""}
                      {m.vision ? " · vision" : ""}
                    </div>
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
