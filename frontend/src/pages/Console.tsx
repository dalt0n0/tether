import { useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { api, Host, wsUrl } from "../api";

interface Entry {
  cmd: string;
  out?: string;
  ok?: boolean;
  ms?: number;
  note?: string;
}

export default function Console() {
  const { id } = useParams();
  const hid = Number(id);
  const nav = useNavigate();
  const [host, setHost] = useState<Host | null>(null);
  const [state, setState] = useState<{ state: string; info?: any; error?: string }>({ state: "connecting" });
  const [log, setLog] = useState<Entry[]>([]);
  const [cmd, setCmd] = useState("");
  const [busy, setBusy] = useState(false);
  const hist = useRef<string[]>([]);
  const hIdx = useRef(-1);
  const ws = useRef<WebSocket | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api<Host[]>("/api/hosts").then((hs) => setHost(hs.find((h) => h.id === hid) || null));
    const s = new WebSocket(wsUrl(`/ws/console/${hid}`));
    ws.current = s;
    s.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "status") setState(m);
      else if (m.type === "result") {
        setBusy(false);
        setLog((l) => {
          const last = l[l.length - 1];
          return [...l.slice(0, -1), { ...last, out: m.output, ok: m.ok, ms: m.duration_ms, note: m.note || (m.timed_out ? "timed out" : m.cancelled ? "cancelled" : "") }];
        });
      } else if (m.type === "error") {
        setBusy(false);
        setLog((l) => [...l, { cmd: "", out: m.message, ok: false }]);
      }
    };
    s.onclose = () => setState((st) => ({ ...st, state: st.state === "error" ? "error" : "closed" }));
    return () => s.close();
  }, [hid]);

  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [log]);

  const run = () => {
    const c = cmd.trim();
    if (!c || busy) return;
    if (c === "cls" || c === "clear") {
      setLog([]);
      setCmd("");
      return;
    }
    hist.current = [c, ...hist.current.filter((x) => x !== c)].slice(0, 100);
    hIdx.current = -1;
    setLog((l) => [...l, { cmd: c }]);
    setBusy(true);
    ws.current?.send(JSON.stringify({ type: "exec", command: c }));
    setCmd("");
  };

  const info = state.info || host?.last_info || {};
  const prompt = `[${host?.name || ""}] PS>`;

  return (
    <div className="page console-page">
      <div className="page-head">
        <h1>Console · {host?.name}</h1>
        <span className={"pill " + (state.state === "connected" ? "green" : state.state === "error" ? "red" : "blue")}>{state.state}</span>
        {info.OS && <span className="muted small">{info.OS} · {info.User}</span>}
        <span className="grow" />
        <button className="btn small" onClick={() => ws.current?.send(JSON.stringify({ type: "status" }))}>Check</button>
        <button className="btn primary small" onClick={async () => {
          const c = await api("/api/conversations", { body: { host_id: hid } });
          nav(`/chat/${c.id}`);
        }}>Ask the agent</button>
      </div>
      {state.error && <div className="error card">{state.error} <Link to="/sessions?new=">Create a connect command</Link></div>}
      <div className="terminal" onClick={() => document.getElementById("term-in")?.focus()}>
        <div className="muted small">
          Session state persists between commands (variables, modules, current directory). Commands typed here run in the elevated PowerShell window on the server, with no approval step, and are written to the audit log. The agent shares this session.
        </div>
        {log.map((e, i) => (
          <div key={i} className="term-entry">
            {e.cmd && <div className="term-cmd"><span className="term-prompt">{prompt}</span> {e.cmd}</div>}
            {e.out === undefined ? <div className="muted">running… <button className="btn ghost small" onClick={() => ws.current?.send(JSON.stringify({ type: "cancel" }))}>Ctrl+C</button></div>
              : <pre className={"term-out" + (e.ok === false ? " err" : "")}>{e.out.trimEnd() || ""}</pre>}
            {e.note && <div className="warn small">{e.note}</div>}
            {e.ms !== undefined && <div className="term-meta">{(e.ms / 1000).toFixed(2)}s</div>}
          </div>
        ))}
        <div className="term-line">
          <span className="term-prompt">{prompt}</span>
          <textarea
            id="term-in"
            autoFocus
            rows={Math.max(1, cmd.split("\n").length)}
            value={cmd}
            disabled={state.state !== "connected"}
            onChange={(e) => setCmd(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                run();
              } else if (e.key === "ArrowUp" && !cmd.includes("\n")) {
                e.preventDefault();
                hIdx.current = Math.min(hist.current.length - 1, hIdx.current + 1);
                setCmd(hist.current[hIdx.current] || "");
              } else if (e.key === "ArrowDown" && !cmd.includes("\n")) {
                e.preventDefault();
                hIdx.current = Math.max(-1, hIdx.current - 1);
                setCmd(hIdx.current < 0 ? "" : hist.current[hIdx.current]);
              } else if (e.key === "c" && e.ctrlKey && busy) {
                ws.current?.send(JSON.stringify({ type: "cancel" }));
              }
            }}
          />
        </div>
        <div ref={end} />
      </div>
      <div className="muted small">Enter runs · Shift+Enter new line · Up/Down for history · <code>cls</code> clears · <Link to="/sessions">back to sessions</Link></div>
    </div>
  );
}
