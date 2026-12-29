import { useEffect, useState } from "react";
import { fmtDur } from "../api";
import type { PlanStep, Queued } from "../useChat";
import { SentFiles } from "./Attachments";
import Icon from "./Icon";

/** Time since a moment on this browser's clock, ticking. */
export function Elapsed({ since }: { since: number }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, []);
  return <span className="tnum">{fmtDur((now - since) / 1000)}</span>;
}

/** The agent's own checklist for the work in hand. Unless the person says otherwise it is open while the agent
 *  works, and folded to one line on phones, once it stops, and while a command needs their attention. */
export function PlanPanel({ plan, running, deciding }: { plan: PlanStep[]; running: boolean; deciding: boolean }) {
  const [choice, setChoice] = useState<boolean | null>(null);
  const open = choice ?? (running && !deciding && window.matchMedia("(min-width: 900px)").matches);
  const done = plan.filter((s) => s.status === "done").length;
  if (!plan.length || done === plan.length) return null;
  const now = plan.find((s) => s.status === "doing") || plan.find((s) => s.status === "todo")!;
  return (
    <section className="plan" aria-label="The agent's plan">
      <button className="plan-head" aria-expanded={open} onClick={() => setChoice(!open)}>
        <Icon name="chevron" size={13} className="chev" />
        <span className="plan-now">{open ? "Plan" : now.text}</span>
        <span className="tnum plan-count">{running ? "" : "Not finished: "}{done} of {plan.length} done</span>
      </button>
      {open && (
        <ol>
          {plan.map((s, i) => {
            const st = s.status === "doing" && !running ? "todo" : s.status;
            return (
              <li key={i} className={st} aria-current={st === "doing" ? "step" : undefined}>
                {st === "done" ? <Icon name="check" size={13} /> : <i />}
                <span>{s.text}</span>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}

/** Messages the agent hasn't read yet. */
export function QueueList({ queue, deciding, canRun, onEdit, onRemove, onSend }: {
  queue: Queued[]; deciding: boolean; canRun: boolean;
  onEdit: (id: number) => void; onRemove: (id: number) => void; onSend: () => void;
}) {
  if (!queue.length) return null;
  const held = queue.filter((m) => m.held).length;
  return (
    <section className={"queue-list" + (held ? " held" : "")} aria-label="Messages waiting for the agent">
      <div className="queue-head">
        <span>{held ? `Not sent: the agent stopped before reading ${held === 1 ? "this" : "these"}`
          : deciding ? "Waiting: the agent reads this after you decide below" : "Waiting: the agent reads this after the current step"}</span>
        {held > 0 && canRun && <button className="btn small" onClick={onSend}>Send now</button>}
      </div>
      <ul>
        {queue.map((m) => (
          <li key={m.id}>
            <div className="queue-text">{m.text}<SentFiles files={m.files} /></div>
            {m.id < 0 ? <span className="muted small queue-sending">Sending</span> : canRun && <>
              <button className="btn ghost small" onClick={() => onEdit(m.id)} title="Take it back into the message box">Edit</button>
              <button className="btn ghost small" onClick={() => onRemove(m.id)} aria-label="Remove this message" title="Remove"><Icon name="x" size={13} /></button>
            </>}
          </li>
        ))}
      </ul>
    </section>
  );
}
