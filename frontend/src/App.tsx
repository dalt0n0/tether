import { useEffect, useState } from "react";
import { Link, NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { api, fmtDur } from "./api";
import Icon, { Mark } from "./components/Icon";
import Login from "./pages/Login";
import Chat from "./pages/Chat";
import PrintChat from "./pages/PrintChat";
import Sessions from "./pages/Sessions";
import Console from "./pages/Console";
import Workflows from "./pages/Workflows";
import Admin from "./pages/Admin";
import Dashboard from "./pages/Dashboard";
import SettingsPage from "./pages/Settings";
import CommandPalette from "./components/CommandPalette";
import MfaSetup from "./components/MfaSetup";
import ChangePassword from "./components/ChangePassword";
import { MeContext } from "./me";
import { ActivityContext, useActivityFeed } from "./activity";
import { ChatsContext, useChatList } from "./chats";
import ChatList from "./components/ChatList";

const NAV = [
  ["/sessions", "Sessions", "sessions"],
  ["/dashboard", "Dashboard", "dashboard"],
  ["/workflows", "Workflows", "workflows"],
  ["/settings", "Settings", "settings"],
  ["/admin", "Admin", "admin"],
] as const;

/** Your connected servers, drawn as short energized line segments. */
const left = (s: number) => (s < 300 ? fmtDur(s) : `${Math.round(s / 60)} min left`);
function LiveSessions() {
  const [rows, setRows] = useState<any[]>([]);
  const [now, setNow] = useState(Date.now() / 1000);
  useEffect(() => {
    const load = () => api<any[]>("/api/sessions").then(setRows).catch(() => {});
    load();
    const a = setInterval(load, 5000), b = setInterval(() => setNow(Date.now() / 1000), 1000);
    return () => { clearInterval(a); clearInterval(b); };
  }, []);
  const skew = rows[0]?.now ? rows[0].now - Date.now() / 1000 : 0;
  return (
    <div className="nav-live">
      <div className="nav-live-head"><span>Connected servers</span><Link to="/sessions">{rows.length ? "Connect another" : "Connect one"}</Link></div>
      {rows.map((s) => (
        <NavLink key={s.host_id} to={`/console/${s.host_id}`} className="live-seg" title={`${s.name}: open console`}>
          <span className={"seg-line" + (s.busy ? " busy" : "")} />
          <span className="nowrap" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{s.name}</span>
          <span className="t">{s.busy ? "busy" : s.idle_closes_at ? left(s.idle_closes_at - now - skew) : "no limit"}</span>
        </NavLink>
      ))}
    </div>
  );
}

/** Admins only: backups are failing, or a newer release is out. The server does the checking; this asks what it knows. */
function AdminNotices() {
  const [version, setVersion] = useState<string | null>(null);
  const [noBackup, setNoBackup] = useState(false);
  useEffect(() => {
    const load = () => api("/api/version").then((r) => { setVersion(r.update); setNoBackup(r.backup_failed); }).catch(() => {});
    load();
    const t = setInterval(load, 15 * 60_000);
    window.addEventListener("tether-update-checked", load);
    return () => { clearInterval(t); window.removeEventListener("tether-update-checked", load); };
  }, []);
  return (
    <>
      {noBackup && <NavLink to="/admin/backups" className="nav-warn fault"><Icon name="warn" size={15} /> Backups are failing</NavLink>}
      {version && (
        <NavLink to="/admin/updates" className="nav-update">
          <Icon name="update" size={15} />
          <span>Update available<b>{version}</b></span>
        </NavLink>
      )}
    </>
  );
}

export default function App() {
  const [me, setMe] = useState<any>(undefined);
  const [navOpen, setNavOpen] = useState(false);
  const nav = useNavigate();
  const loc = useLocation();
  useEffect(() => setNavOpen(false), [loc.pathname]);
  const ready = !!me && !me.must_change_password && !(me.require_mfa && !me.mfa_enabled);
  const feed = useActivityFeed(ready && me.role !== "viewer");
  const chats = useChatList(ready, feed.chats);
  const asking = Object.values(feed.chats).filter((c) => c.state === "waiting").length;
  const askingMark = asking > 0 && <span className="nav-count" aria-label={`${asking} waiting for your approval`}>{asking}</span>;

  const load = () => api("/api/me").then(setMe).catch(() => setMe(null));
  useEffect(() => {
    load();
    const h = () => setMe(null);
    window.addEventListener("hz-unauthorized", h);
    return () => window.removeEventListener("hz-unauthorized", h);
  }, []);

  if (me === undefined) return <div className="center muted">Loading…</div>;
  if (me === null) return <Login onDone={load} />;
  if (me.must_change_password)
    return (
      <div className="center">
        <div className="card login">
          <div className="brand big"><Mark size={26} /> Choose your password</div>
          <div className="muted small">You signed in with a one-time password. Pick your own to continue.</div>
          <ChangePassword onDone={load} />
        </div>
      </div>
    );
  if (me.require_mfa && !me.mfa_enabled)
    return (
      <div className="center">
        <div className="card login">
          <div className="brand big"><Mark size={26} /> Set up two-factor sign-in</div>
          <div className="muted small">This server requires an authenticator app for every account.</div>
          <MfaSetup onDone={load} />
        </div>
      </div>
    );

  const isAdmin = me.role === "admin";
  const printing = loc.pathname.match(/^\/chat\/(\d+)\/print$/);
  if (printing) return <MeContext.Provider value={me}><PrintChat id={Number(printing[1])} /></MeContext.Provider>;
  return (
    <MeContext.Provider value={me}>
    <ActivityContext.Provider value={feed}>
    <ChatsContext.Provider value={chats}>
    <div className="shell">
      <header className="topbar">
        <button className="btn ghost small" aria-label="Open menu" aria-expanded={navOpen} onClick={() => setNavOpen(true)}><Icon name="menu" size={18} /></button>
        <Mark size={20} /> <b>Tether</b>
        {askingMark}
      </header>
      {navOpen && <div className="nav-scrim" onClick={() => setNavOpen(false)} />}
      <aside className={"nav" + (navOpen ? " open" : "")} onClick={(e) => (e.target as Element).closest("a") && setNavOpen(false)}>
        <div className="nav-top">
          <Link to="/chat" className="brand"><Mark /> Tether</Link>
          {me.role !== "viewer" && <Link to="/chat" className="btn small"><Icon name="plus" size={13} /> New chat</Link>}
        </div>
        <ChatList />
        {me.role !== "viewer" && <LiveSessions />}
        <nav className="nav-pages" aria-label="Pages">
          {NAV.filter(([to]) => (to !== "/admin" || isAdmin) && (to !== "/workflows" || me.workflows_enabled)).map(([to, label, icon]) => (
            <NavLink key={to} to={to} className={({ isActive }) => "navlink" + (isActive ? " active" : "")}>
              <Icon name={icon} size={16} />
              {label}
            </NavLink>
          ))}
        </nav>
        <div className="nav-foot">
          {!me.has_provider && (
            <NavLink to={me.provider_mode === "personal" ? "/settings" : isAdmin ? "/admin/providers" : "/settings"} className="nav-warn">
              <Icon name="warn" size={15} />
              {me.provider_mode === "personal" ? "Add your model provider" : isAdmin ? "Add a model provider" : "No model provider yet"}
            </NavLink>
          )}
          {isAdmin && <AdminNotices />}
          <div className="me-row">
            <div className="me-name"><b>{me.display_name || me.username}</b><span>{me.role}</span></div>
            <button
              className="btn ghost small" title="Sign out" aria-label="Sign out"
              onClick={async () => {
                await api("/api/logout", { method: "POST" });
                setMe(null);
                nav("/");
              }}
            >
              <Icon name="signout" size={15} />
            </button>
          </div>
          <div className="nav-small">
            <span><kbd>Ctrl</kbd> <kbd>K</kbd> commands</span>
            {me.version && <span className="version" title="Tether version">v{me.version}</span>}
          </div>
        </div>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<Navigate to="/chat" replace />} />
          <Route path="/chat" element={<Chat />} />
          <Route path="/chat/:id" element={<Chat />} />
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/sessions" element={<Sessions />} />
          <Route path="/hosts" element={<Navigate to="/sessions" replace />} />
          <Route path="/console/:id" element={<Console />} />
          {me.workflows_enabled && <Route path="/workflows" element={<Workflows />} />}
          <Route path="/settings" element={<SettingsPage />} />
          {isAdmin && <Route path="/admin" element={<Navigate to="/admin/users" replace />} />}
          {isAdmin && <Route path="/admin/:tab" element={<Admin />} />}
          {isAdmin && <Route path="/users" element={<Navigate to="/admin/users" replace />} />}
          {isAdmin && <Route path="/audit" element={<Navigate to="/admin/audit" replace />} />}
          <Route path="/mcp" element={<Navigate to={isAdmin ? "/admin/mcp" : "/settings"} replace />} />
          <Route path="*" element={<Navigate to="/chat" replace />} />
        </Routes>
      </main>
      <CommandPalette />
    </div>
    </ChatsContext.Provider>
    </ActivityContext.Provider>
    </MeContext.Provider>
  );
}
