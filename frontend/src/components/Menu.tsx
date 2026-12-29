import { type ReactNode, useEffect, useRef, useState } from "react";

/** A button that opens a small panel under it (or above it). Closes on a click elsewhere, Escape, or close(). */
export default function Menu({ label, title, className = "btn small", up = false, right = false, children }: {
  label: ReactNode; title: string; className?: string; up?: boolean; right?: boolean; children: (close: () => void) => ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => !ref.current?.contains(e.target as Node) && setOpen(false);
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); button.current?.focus(); } };
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", key);
    return () => { document.removeEventListener("mousedown", away); document.removeEventListener("keydown", key); };
  }, [open]);
  return (
    <div className="dropdown" ref={ref}>
      <button ref={button} className={className} title={title} aria-label={typeof label === "string" ? undefined : title} aria-expanded={open} onClick={() => setOpen(!open)}>{label}</button>
      {open && <div className={"menu" + (up ? " up" : "") + (right ? " right" : "")}>{children(() => setOpen(false))}</div>}
    </div>
  );
}
