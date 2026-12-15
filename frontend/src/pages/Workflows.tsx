import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { api, Host, Mode } from "../api";
import { useMe } from "../me";
import ModelSelect from "../components/ModelSelect";

interface Workflow {
  id: number;
  slug: string;
  name: string;
  description: string;
  category: string;
  prompt: string;
  requires_host: number;
  args_hint: string;
  default_mode: Mode | null;
  builtin: number;
}

export default function Workflows() {
  const { can } = useMe();
  const [wfs, setWfs] = useState<Workflow[]>([]);
  const [hosts, setHosts] = useState<Host[]>([]);
  const [run, setRun] = useState<Workflow | null>(null);
  const [edit, setEdit] = useState<Partial<Workflow> | null>(null);
  const [form, setForm] = useState({ host_id: "", args: "", mode: "", model: "" });
  const [err, setErr] = useState("");
  const nav = useNavigate();
  const load = () => api<Workflow[]>("/api/workflows").then(setWfs);
  useEffect(() => {
    load();
    api<Host[]>("/api/hosts").then(setHosts);
    api("/api/settings").then((s) => setForm((f) => ({ ...f, model: s.default_model })));
  }, []);

  const cats = Array.from(new Set(wfs.map((w) => w.category)));

  const start = async () => {
    if (!run) return;
    setErr("");
    try {
      const r = await api(`/api/workflows/${run.id}/run`, {
        body: { host_id: form.host_id ? Number(form.host_id) : null, args: form.args, mode: form.mode || null, model: form.model || null },
      });
      nav(`/chat/${r.conversation_id}`);
    } catch (e: any) {
      setErr(e.message);
    }
  };

  const saveEdit = async () => {
    if (!edit) return;
    const body = { name: edit.name, description: edit.description || "", category: edit.category || "Custom", prompt: edit.prompt,
                   requires_host: edit.requires_host !== 0, args_hint: edit.args_hint || "", default_mode: edit.default_mode || null };
    await api(edit.id ? `/api/workflows/${edit.id}` : "/api/workflows", { method: edit.id ? "PUT" : "POST", body });
    setEdit(null);
    load();
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>Workflows</h1>
        <span className="muted">Playbooks the agent runs end to end. Use <code>{"{args}"}</code> in a prompt for run-time input.</span>
        <span className="grow" />
        {can("admin") && <button className="btn primary" onClick={() => setEdit({ category: "Custom", requires_host: 1, prompt: "" })}>+ New workflow</button>}
      </div>
      {cats.map((c) => (
        <div key={c}>
          <h3 className="cat">{c}</h3>
          <div className="wf-grid">
            {wfs.filter((w) => w.category === c).map((w) => (
              <div key={w.id} className="card wf">
                <div className="row gap">
                  <b className="grow">{w.name}</b>
                  {w.builtin ? <span className="pill">built-in</span> : <span className="pill blue">custom</span>}
                </div>
                <div className="muted small grow">{w.description}</div>
                <div className="row gap">
                  {can("operator") && <button className="btn primary small" onClick={() => { setRun(w); setForm((f) => ({ ...f, args: "", mode: w.default_mode || "" })); }}>Run</button>}
                  {can("admin") && <button className="btn ghost small" onClick={() => setEdit(w)}>Edit</button>}
                  {can("admin") && !w.builtin && <button className="btn ghost small danger-text" onClick={async () => { if (confirm(`Delete ${w.name}?`)) { await api(`/api/workflows/${w.id}`, { method: "DELETE" }); load(); } }}>Delete</button>}
                </div>
              </div>
            ))}
          </div>
        </div>
      ))}

      {run && (
        <div className="modal-bg" onClick={() => setRun(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Run: {run.name}</h3>
            <p className="muted small">{run.description}</p>
            <label>Host
              <select value={form.host_id} onChange={(e) => setForm({ ...form, host_id: e.target.value })}>
                <option value="">{run.requires_host ? "Choose a host…" : "None"}</option>
                {hosts.map((h) => <option key={h.id} value={h.id}>{h.name}{h.connected ? " ● connected" : " (not connected)"}</option>)}
              </select>
            </label>
            <label>{run.args_hint || "Extra instructions (optional)"}
              <input value={form.args} onChange={(e) => setForm({ ...form, args: e.target.value })} />
            </label>
            <div className="row gap">
              <label className="grow">Approval mode
                <select value={form.mode} onChange={(e) => setForm({ ...form, mode: e.target.value })}>
                  <option value="">Default ({run.default_mode || "host / approve"})</option>
                  <option value="approve">Approve</option>
                  <option value="auto">Auto</option>
                  <option value="readonly">Read-only</option>
                </select>
              </label>
              <label>Model<ModelSelect value={form.model} onChange={(m) => setForm({ ...form, model: m })} /></label>
            </div>
            <details><summary className="muted small">Prompt</summary><pre className="code">{run.prompt}</pre></details>
            {err && <div className="error">{err}</div>}
            <div className="row gap">
              <button className="btn primary" disabled={!!run.requires_host && !form.host_id} onClick={start}>Start</button>
              <button className="btn ghost" onClick={() => setRun(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>{edit.id ? "Edit workflow" : "New workflow"}</h3>
            {edit.builtin ? <div className="warn small">Saving turns this built-in into a custom copy that updates no longer overwrite.</div> : null}
            <div className="grid2">
              <label>Name<input value={edit.name || ""} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
              <label>Category<input value={edit.category || ""} onChange={(e) => setEdit({ ...edit, category: e.target.value })} /></label>
            </div>
            <label>Description<input value={edit.description || ""} onChange={(e) => setEdit({ ...edit, description: e.target.value })} /></label>
            <label>Prompt<textarea rows={10} value={edit.prompt || ""} onChange={(e) => setEdit({ ...edit, prompt: e.target.value })} /></label>
            <div className="grid2">
              <label>Argument hint<input value={edit.args_hint || ""} onChange={(e) => setEdit({ ...edit, args_hint: e.target.value })} placeholder="e.g. Service name" /></label>
              <label>Default mode
                <select value={edit.default_mode || ""} onChange={(e) => setEdit({ ...edit, default_mode: (e.target.value || null) as any })}>
                  <option value="">(host / approve)</option><option value="approve">Approve</option><option value="auto">Auto</option><option value="readonly">Read-only</option>
                </select>
              </label>
            </div>
            <label className="check"><input type="checkbox" checked={edit.requires_host !== 0} onChange={(e) => setEdit({ ...edit, requires_host: e.target.checked ? 1 : 0 })} /> Requires a host</label>
            <div className="row gap">
              <button className="btn primary" disabled={!edit.name || !edit.prompt} onClick={saveEdit}>Save</button>
              <button className="btn ghost" onClick={() => setEdit(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
