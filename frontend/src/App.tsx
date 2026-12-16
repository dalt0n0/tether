import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useNavigate } from "react-router-dom";
import { api } from "./api";
import Login from "./pages/Login";
import Chat from "./pages/Chat";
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

const NAV = [
  ["/chat", "Chat", "M4 5h16v11H8l-4 4z"],
  ["/dashboard", "Dashboard", "M4 20V10m6 10V4m6 16v-7m4 7H2"],
  ["/sessions", "Sessions", "M3 5h18v6H3zM3 13h18v6H3zM7 8h.01M7 16h.01"],
  ["/workflows", "Workflows", "M5 4h6v6H5zM13 14h6v6h-6zM8 10v4a2 2 0 0 0 2 2h3"],
  ["/settings", "Settings", "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM4 12h2m12 0h2M12 4v2m0 12v2"],
  ["/admin", "Admin", "M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6zM9 12l2 2 4-4"],
] as const;

export default function App() {
  const [me, setMe] = useState<any>(undefined);
  const nav = useNavigate();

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
          <div className="brand big"><span className="logo">T</span> Choose your password</div>
          <div className="muted small">You signed in with a one-time password. Pick your own to continue.</div>
          <ChangePassword onDone={load} />
        </div>
      </div>
    );
  if (me.require_mfa && !me.mfa_enabled)
    return (
      <div className="center">
        <div className="card login">
          <div className="brand big"><span className="logo">T</span> Set up two-factor sign-in</div>
          <div className="muted small">This server requires an authenticator app for every account.</div>
          <MfaSetup onDone={load} />
        </div>
      </div>
    );

  const isAdmin = me.role === "admin";
  return (
    <MeContext.Provider value={me}>
    <div className="shell">
      <aside className="nav">
        <div className="brand">
          <span className="logo">T</span> Tether
        </div>
        {NAV.filter(([to]) => (to !== "/admin" || isAdmin) && (to !== "/workflows" || me.workflows_enabled)).map(([to, label, d]) => (
          <NavLink key={to} to={to} className={({ isActive }) => "navlink" + (isActive ? " active" : "")}>
            <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
              <path d={d} />
            </svg>
            {label}
          </NavLink>
        ))}
        <div className="nav-foot">
          <div className="kbd-hint">
            <kbd>Ctrl</kbd> <kbd>K</kbd> command bar
          </div>
          {!me.has_provider && (
            <NavLink to={me.provider_mode === "personal" ? "/settings" : isAdmin ? "/admin/providers" : "/settings"} className="warn small">
              {me.provider_mode === "personal" ? "Add your model provider" : isAdmin ? "Add a model provider" : "No model provider yet"}
            </NavLink>
          )}
          <div className="muted small">{me.display_name || me.username} · {me.role}</div>
          <button
            className="btn ghost small"
            onClick={async () => {
              await api("/api/logout", { method: "POST" });
              setMe(null);
              nav("/");
            }}
          >
            Sign out
          </button>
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
    </MeContext.Provider>
  );
}
