import { useEffect, useState } from "react";
import { api, fmtTime } from "../api";
import { ROLE_INFO, Role, useMe } from "../me";

interface U {
  id: number;
  username: string;
  display_name: string;
  role: Role;
  disabled: boolean;
  mfa: boolean;
  must_change_password: boolean;
  entra_linked: boolean;
  last_login: number | null;
  created_at: number;
  created_by: string | null;
}

/** Shows a one-time password exactly once, with a copy button. */
function OneTime({ who, pw, onClose }: { who: string; pw: string; onClose: () => void }) {
  const [copied, setCopied] = useState(false);
  return (
    <div className="modal-bg">
      <div className="modal">
        <h3>One-time password for {who}</h3>
        <p className="small">Give this to {who} over a channel you trust. It works once: they must choose their own password at first
          sign-in{" "}and then set up two-factor. It won't be shown again.</p>
        <div className="cmdbox"><code>{pw}</code>
          <button className="btn small" onClick={() => { navigator.clipboard.writeText(pw); setCopied(true); }}>{copied ? "Copied" : "Copy"}</button>
        </div>
        <div className="row gap"><button className="btn primary" onClick={onClose}>Done</button></div>
      </div>
    </div>
  );
}

export default function Users() {
  const { me } = useMe();
  const [users, setUsers] = useState<U[]>([]);
  const [add, setAdd] = useState<{ username: string; display_name: string; role: Role } | null>(null);
  const [edit, setEdit] = useState<U | null>(null);
  const [secret, setSecret] = useState<{ who: string; pw: string } | null>(null);
  const [err, setErr] = useState("");

  const load = () => api<U[]>("/api/users").then(setUsers).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);

  const act = async (fn: () => Promise<any>) => {
    setErr("");
    try { await fn(); await load(); } catch (e: any) { setErr(e.message); }
  };

  return (
    <div className="page">
      <div className="page-head">
        <h1>Users</h1>
        <span className="muted">Every action is recorded in the audit log under the account that did it. With Entra sign-in on, add people by their UPN (e.g. alice@company.com), or give them a Tether app role in Entra and they are added at first sign-in.</span>
        <span className="grow" />
        <button className="btn primary" onClick={() => setAdd({ username: "", display_name: "", role: "operator" })}>+ Add user</button>
      </div>
      {err && <div className="error card">{err}</div>}
      <div className="card flush">
        <table className="table">
          <thead><tr><th>User</th><th>Role</th><th>Two-factor</th><th>Last sign-in</th><th>Status</th><th /></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id} className={u.disabled ? "muted" : ""}>
                <td><b>{u.display_name || u.username}</b>{u.display_name && <div className="muted small">{u.username}</div>}
                  {u.username === me?.username && <span className="pill">you</span>}</td>
                <td><span className={"pill " + (u.role === "admin" ? "blue" : u.role === "operator" ? "green" : "")}>{u.role}</span></td>
                <td>{u.entra_linked ? <span className="pill blue">Entra</span> : u.mfa ? <span className="pill green">on</span> : <span className="pill warn">not set up</span>}</td>
                <td className="small">{u.last_login ? fmtTime(u.last_login) : "never"}</td>
                <td className="small">{u.disabled ? <span className="pill red">disabled</span> : u.must_change_password ? <span className="pill warn">{u.entra_linked ? "active" : "awaiting first sign-in"}</span> : "active"}</td>
                <td className="row gap">
                  <button className="btn ghost small" onClick={() => setEdit(u)}>Manage</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="card small">
        {(Object.keys(ROLE_INFO) as Role[]).map((r) => <div key={r}><b>{r}</b>: {ROLE_INFO[r]}</div>)}
      </div>

      {add && (
        <div className="modal-bg" onClick={() => setAdd(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>Add user</h3>
            <div className="grid2">
              <label>Username<input autoFocus value={add.username} onChange={(e) => setAdd({ ...add, username: e.target.value })} placeholder="alice or alice@company.com" /></label>
              <label>Display name<input value={add.display_name} onChange={(e) => setAdd({ ...add, display_name: e.target.value })} placeholder="Alice Smith" /></label>
            </div>
            <label>Role
              <select value={add.role} onChange={(e) => setAdd({ ...add, role: e.target.value as Role })}>
                <option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Admin</option>
              </select>
            </label>
            <div className="muted small">{ROLE_INFO[add.role]}</div>
            {err && <div className="error">{err}</div>}
            <div className="row gap">
              <button className="btn primary" disabled={!add.username.trim()} onClick={() => act(async () => {
                const r = await api("/api/users", { body: add });
                setAdd(null);
                setSecret({ who: r.username, pw: r.temporary_password });
              })}>Create</button>
              <button className="btn ghost" onClick={() => setAdd(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>{edit.display_name || edit.username}</h3>
            <div className="muted small">Created {fmtTime(edit.created_at)}{edit.created_by ? ` by ${edit.created_by}` : ""}</div>
            <div className="grid2">
              <label>Display name<input value={edit.display_name} onChange={(e) => setEdit({ ...edit, display_name: e.target.value })} /></label>
              <label>Role
                <select value={edit.role} onChange={(e) => setEdit({ ...edit, role: e.target.value as Role })}>
                  <option value="viewer">Viewer</option><option value="operator">Operator</option><option value="admin">Admin</option>
                </select>
              </label>
            </div>
            <div className="muted small">{ROLE_INFO[edit.role]}</div>
            {err && <div className="error">{err}</div>}
            <div className="row gap">
              <button className="btn primary" onClick={() => act(async () => {
                await api(`/api/users/${edit.id}`, { method: "PUT", body: { display_name: edit.display_name, role: edit.role } });
                setEdit(null);
              })}>Save</button>
              <button className="btn ghost" onClick={() => setEdit(null)}>Cancel</button>
            </div>
            <hr />
            <div className="row gap wrap">
              <button className="btn small" onClick={() => confirm(`Reset ${edit.username}'s password? They are signed out and get a new one-time password.`) && act(async () => {
                const r = await api(`/api/users/${edit.id}/reset-password`, { method: "POST" });
                setSecret({ who: edit.username, pw: r.temporary_password });
                setEdit(null);
              })}>Reset password</button>
              {edit.mfa && <button className="btn small" onClick={() => confirm(`Reset two-factor for ${edit.username}? They are signed out and must set it up again.`) && act(async () => {
                await api(`/api/users/${edit.id}/reset-mfa`, { method: "POST" });
                setEdit(null);
              })}>Reset two-factor</button>}
              {edit.username !== me?.username && <>
                <button className="btn small" onClick={() => act(async () => {
                  await api(`/api/users/${edit.id}`, { method: "PUT", body: { disabled: !edit.disabled } });
                  setEdit(null);
                })}>{edit.disabled ? "Enable" : "Disable (signs them out)"}</button>
                <button className="btn ghost small danger-text" onClick={() => confirm(`Delete ${edit.username}? Their audit history stays.`) && act(async () => {
                  await api(`/api/users/${edit.id}`, { method: "DELETE" });
                  setEdit(null);
                })}>Delete</button>
              </>}
            </div>
          </div>
        </div>
      )}
      {secret && <OneTime who={secret.who} pw={secret.pw} onClose={() => setSecret(null)} />}
    </div>
  );
}
