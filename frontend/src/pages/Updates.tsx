import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { api, fmtTime } from "../api";
import Icon from "../components/Icon";

const REPO = "https://github.com/dalt0n0/tether";

const backup = (v: string) => `cd /opt/tether && docker compose stop
docker run --rm --network none --volumes-from tether:ro --user 0 --entrypoint tar tether:latest -C /data -czf - . > /root/tether-data-before-${v}.tgz`;

const install = {
  git: (v: string) => `cd /opt/tether && git fetch --tags && git checkout v${v} && bash deploy/install.sh`,
  files: (v: string) => `cd /opt/tether && curl -fsSL ${REPO}/archive/refs/tags/v${v}.tar.gz -o /root/tether-${v}.tgz && tar -tzf /root/tether-${v}.tgz > /dev/null && rm -rf backend frontend deploy && tar -xzf /root/tether-${v}.tgz --strip-components=1 && bash deploy/install.sh`,
};

function Command({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  return (
    <div className="cmd-block">
      <pre className="mono">{text}</pre>
      <button className="btn small" aria-label={`Copy the ${label} command`} onClick={copy}>
        <Icon name={copied ? "check" : "copy"} size={13} /> {copied ? "Copied" : "Copy"}
      </button>
    </div>
  );
}

export default function Updates({ onChecked }: { onChecked?: () => void }) {
  const [u, setU] = useState<any>(null);
  const [how, setHow] = useState<"git" | "files">("git");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => { api("/api/admin/updates").then(setU).catch((e) => setErr(e.message)); }, []);
  if (!u) return <div className="page narrow muted">{err || "Loading…"}</div>;

  const check = async () => {
    setBusy(true); setErr("");
    try { setU(await api("/api/admin/updates/check", { method: "POST" })); onChecked?.(); }
    catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  const setAuto = async (on: boolean) => {
    setErr("");
    try { await api("/api/settings", { method: "PUT", body: { update_check: on } }); setU({ ...u, auto_check: on }); }
    catch (e: any) { setErr(e.message); }
  };
  const rel = u.latest;
  const open = [u.sessions && `${u.sessions} server session${u.sessions === 1 ? "" : "s"}`,
    u.running_chats && `${u.running_chats} running chat${u.running_chats === 1 ? "" : "s"}`].filter(Boolean).join(" and ");

  return (
    <div className="page narrow">
      <div className="page-head"><h1>Updates</h1></div>
      <div className="title-block">
        <div className="f"><div className="label">Running</div><div className="v">{u.version}</div></div>
        <div className="f"><div className="label">Latest release</div>
          <div className="v">{rel ? rel.version : u.checked_at && !u.error ? "Up to date" : "Unknown"}</div></div>
        <div className="f"><div className="label">Last checked</div><div className="v">{u.checked_at ? fmtTime(u.checked_at) : "Never"}</div></div>
      </div>
      <div className="row gap update-check">
        <button className="btn" disabled={busy} onClick={check}>{busy ? "Checking…" : "Check now"}</button>
        <label className="check"><input type="checkbox" checked={u.auto_check} onChange={(e) => setAuto(e.target.checked)} /> Check GitHub for a new release twice a day</label>
      </div>
      {(err || u.error) && <div className="error" role="alert">{err || u.error}</div>}

      {rel && (
        <>
          <div className="card">
            <h3>Install {rel.version}</h3>
            {rel.major && <p className="warn">This is a major version, so it may need changes to your setup. Read its upgrade notes below before you start.</p>}
            <p className="muted small">Run these as root on the machine that hosts Tether. They assume it is installed in /opt/tether.
              Tether is offline until the installer finishes, usually a few minutes{open ? <>, and this ends <b>{open}</b> open right now</> : ""}.</p>
            <h4>1. Stop Tether and back up its data</h4>
            <Command label="backup" text={backup(rel.version)} />
            <h4>2. Install the release</h4>
            <div className="seg" role="group" aria-label="How Tether was installed">
              <button className={how === "git" ? "on" : ""} aria-pressed={how === "git"} onClick={() => setHow("git")}>Installed with git clone</button>
              <button className={how === "files" ? "on" : ""} aria-pressed={how === "files"} onClick={() => setHow("files")}>Copied without git</button>
            </div>
            <Command label="install" text={install[how](rel.version)} />
            <p className="muted small">Your .env, certificate and database are kept. If you've edited docker-compose.yml, save your copy first.</p>
          </div>
          <div className="card">
            <h3>What's new</h3>
            {rel.notes ? <div className="md"><ReactMarkdown remarkPlugins={[remarkGfm]}>{rel.notes}</ReactMarkdown></div> : <p className="muted">This release has no notes.</p>}
            <p className="small"><a href={rel.url} target="_blank" rel="noreferrer">View {rel.version} on GitHub</a></p>
          </div>
        </>
      )}
      {!rel && <p className="muted small"><a href={u.releases_url} target="_blank" rel="noreferrer">All releases on GitHub</a></p>}
    </div>
  );
}
