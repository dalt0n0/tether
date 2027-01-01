import { useEffect, useState } from "react";
import { api, fmtTime } from "../api";
import Command from "../components/Command";
import Icon from "../components/Icon";

// One line each: the restore asks a question, and the next line of a multi-line paste would become the answer.
// Tether starts again whatever happens; when nothing was restored, that is with its current database.
const command = (flags: string, args: string) =>
  `cd /opt/tether && docker compose stop tether && docker compose run --rm --no-deps ${flags}tether python -m app.backup restore ${args}; docker compose up -d`;
const fromFolder = (f: string) => command("", f);
const fromFile = (f: string) => command("-T ", `- --yes < /root/${f}`);

// The server keeps the time as minutes after midnight UTC; people pick it in their own time zone.
const offset = () => new Date().getTimezoneOffset();
const wrap = (m: number) => ((m % 1440) + 1440) % 1440;
const toClock = (utc: number) => {
  const m = wrap(utc - offset());
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
};
const toUtc = (clock: string) => {
  const [h, m] = clock.split(":").map(Number);
  return wrap(h * 60 + m + offset());
};
const spoken = (utc: number) => new Date(`2000-01-01T${toClock(utc)}`).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
const size = (b: number) => (b < 1024 * 1024 ? `${Math.max(1, Math.round(b / 1024))} KB` : `${(b / 1024 / 1024).toFixed(1)} MB`);

export default function Backups({ onChange }: { onChange?: () => void }) {
  const [b, setB] = useState<any>(null);
  const [form, setForm] = useState<{ enabled: boolean; clock: string; days: string }>({ enabled: true, clock: "02:00", days: "14" });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [saved, setSaved] = useState(false);
  const [where, setWhere] = useState<"folder" | "file">("folder");
  const show = (r: any) => { setB(r); setForm({ enabled: r.enabled, clock: toClock(r.minute), days: String(r.keep_days) }); };
  const load = () => api("/api/admin/backups").then(show).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, []);
  if (!b) return <div className="page narrow muted">{err || "Loading…"}</div>;

  const now = async () => {
    setBusy(true); setErr("");
    try { setB(await api("/api/admin/backups", { method: "POST" })); }
    catch (e: any) {
      const r = await api("/api/admin/backups").catch(() => null);
      if (r) setB(r);
      if (r?.problem !== e.message) setErr(e.message);
    }
    setBusy(false);
    onChange?.();
  };
  const put = async (body: Record<string, unknown>) => {
    setErr("");
    try { await api("/api/settings", { method: "PUT", body }); await load(); onChange?.(); return true; }
    catch (e: any) { setErr(e.message); return false; }
  };
  const save = async () => {
    if (!form.clock) return setErr("Pick a time for the daily backup.");
    if (await put({ backup_enabled: form.enabled, backup_minute: toUtc(form.clock), backup_keep_days: Number(form.days) })) {
      setSaved(true);
      setTimeout(() => setSaved(false), 2500);
    }
  };
  const newest = b.backups[0]?.name || "FILE.tbk";

  if (!b.available) return (
    <div className="page narrow">
      <div className="page-head"><h1>Backups</h1></div>
      <p>This Tether has no backup folder. Set <code>BACKUP_DIR</code> to a folder it can write to and restart it.</p>
    </div>
  );
  return (
    <div className="page narrow">
      <div className="page-head"><h1>Backups</h1></div>
      <div className="title-block">
        <div className="f"><div className="label">Last backup</div><div className="v">{b.last_ok ? fmtTime(b.last_ok) : "None yet"}</div></div>
        <div className="f"><div className="label">Kept</div><div className="v">{b.backups.length}</div></div>
        <div className="f"><div className="label">Schedule</div><div className="v">{b.enabled ? `Daily at ${spoken(b.minute)}` : "Off"}</div></div>
      </div>
      {b.problem && <div className="error backup-error" role="alert">{b.problem}</div>}
      {err && <div className="error backup-error" role="alert">{err}</div>}

      {!b.key_saved && (
        <div className="card key-note">
          <h3>Save your SECRET_KEY somewhere else</h3>
          <p>Backups are encrypted with it. If this machine is lost and the key with it, no backup can be opened. This shows the key
            on the machine that hosts Tether; put it in your password manager.</p>
          <Command label="show key" text="grep ^SECRET_KEY= /opt/tether/.env" />
          <button className="btn" onClick={() => put({ backup_key_saved: true })}>I've saved it</button>
        </div>
      )}

      <div className="card">
        <h3>Daily backup</h3>
        <label className="check"><input type="checkbox" checked={form.enabled} onChange={(e) => setForm({ ...form, enabled: e.target.checked })} /> Back up once a day</label>
        <div className="backup-when">
          <label>At <input type="time" value={form.clock} disabled={!form.enabled} onChange={(e) => setForm({ ...form, clock: e.target.value })} /> your time</label>
          <label>Keep <input type="number" min={1} max={365} value={form.days} onChange={(e) => setForm({ ...form, days: e.target.value })} /> days</label>
        </div>
        <p className="muted small">
          {!b.path
            ? <>Saved to a Docker volume on the machine that runs Tether. <span className="warn">If that machine is lost, so are the backups. Set BACKUP_PATH in
              its .env to a folder on another machine, or download a copy now and then.</span></>
            : <>Saved to <code>{b.path}</code> on the host. {b.same_disk
              ? <span className="warn">That is the same disk as Tether's data, so losing the disk loses both. If it should be a network share, check that it is mounted.</span>
              : "Make sure that folder is on another machine, or copied to one."}</>}
        </p>
        <div className="row gap wrap">
          <button className="btn primary" onClick={save}>Save</button>
          <button className="btn" disabled={busy} onClick={now}>{busy ? "Backing up…" : "Back up now"}</button>
          {saved && <span className="ok" role="status">Saved.</span>}
        </div>
      </div>

      {b.backups.length > 0 && (
        <div className="card flush table-wrap">
          <table className="table">
            <thead><tr><th>Made</th><th>File</th><th className="num">Size</th><th aria-label="Download" /></tr></thead>
            <tbody>
              {b.backups.map((x: any) => (
                <tr key={x.name}>
                  <td className="nowrap">{fmtTime(x.created_at)}</td>
                  <td className="mono small">{x.name}</td>
                  <td className="num nowrap">{size(x.size)}</td>
                  <td className="num"><a className="btn ghost small" href={`/api/admin/backups/${x.name}`} download aria-label={`Download the backup from ${fmtTime(x.created_at)}`}><Icon name="update" size={13} /> Download</a></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <div className="card">
        <h3>Restore a backup</h3>
        <p className="muted small">Run this as root on the machine that hosts Tether. It replaces all users, chats, settings and the audit log with those in
          the backup, and everyone has to sign in again. The current database is kept next to the restored one.</p>
        <div className="seg" role="group" aria-label="Where the backup is">
          <button className={where === "folder" ? "on" : ""} aria-pressed={where === "folder"} onClick={() => setWhere("folder")}>In the backup folder</button>
          <button className={where === "file" ? "on" : ""} aria-pressed={where === "file"} onClick={() => setWhere("file")}>A downloaded file in /root</button>
        </div>
        <Command label="restore" text={(where === "folder" ? fromFolder : fromFile)(newest)} />
        <p className="muted small">On a new machine, install Tether first and put the old SECRET_KEY into its .env.</p>
      </div>
    </div>
  );
}
