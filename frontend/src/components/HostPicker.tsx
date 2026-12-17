import { useEffect, useRef, useState } from "react";
import { Host } from "../api";
import Icon from "./Icon";

export const MAX_HOSTS = 20;

/** Which servers a chat works on: any number of connected servers; the first is where commands go by default. */
export default function HostPicker({ hosts, value, onChange }: {
  hosts: Host[];
  value: number[];
  onChange: (ids: number[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const h = (e: MouseEvent) => ref.current && !ref.current.contains(e.target as Node) && setOpen(false);
    const k = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", h);
    document.addEventListener("keydown", k);
    return () => { document.removeEventListener("mousedown", h); document.removeEventListener("keydown", k); };
  }, []);
  const byId = new Map(hosts.map((h) => [h.id, h]));
  const names = value.map((id) => byId.get(id)?.name || `#${id}`);
  const shown = hosts.filter((h) => h.connected || value.includes(h.id));
  const toggle = (id: number) => onChange(value.includes(id) ? value.filter((x) => x !== id) : [...value, id].slice(0, MAX_HOSTS));
  const label = !names.length ? "None attached" : names.length === 1 ? names[0] : `${names[0]} +${names.length - 1}`;
  return (
    <div className="dropdown host-picker" ref={ref}>
      <button className="btn select" aria-haspopup="true" aria-expanded={open} onClick={() => setOpen(!open)}
        title={names.length ? `Attached: ${names.join(", ")}` : "Attach one or more servers"}>
        <Icon name="server" size={13} /> {label} <Icon name="chevron" size={12} className="chev-down" />
      </button>
      {open && (
        <div className="menu" role="group" aria-label="Attached servers">
          <div className="menu-group">Servers in this chat</div>
          <div className="menu-scroll">
            {!shown.length && <div className="muted small menu-note">No servers connected. They appear under Sessions once connect.ps1 runs.</div>}
            {shown.map((h) => {
              const on = value.includes(h.id);
              return (
                <label key={h.id} className={"menu-item check-item" + (on ? " sel" : "")}>
                  <input type="checkbox" checked={on} disabled={!on && value.length >= MAX_HOSTS} onChange={() => toggle(h.id)} />
                  <span className="grow">{h.name}{!h.connected && <span className="muted small"> · session ended</span>}</span>
                  {on && value[0] === h.id && value.length > 1 && <span className="pill small-pill">default</span>}
                </label>
              );
            })}
          </div>
          {value.length > 1 && <div className="menu-foot muted small">The agent runs on the default server unless it names others; it can run a check on all of them at once.</div>}
          {value.length > 0 && <div className="menu-foot"><button className="btn ghost small" onClick={() => onChange([])}>Detach all</button></div>}
        </div>
      )}
    </div>
  );
}
