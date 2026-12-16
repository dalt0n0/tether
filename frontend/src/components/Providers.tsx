import { useEffect, useState } from "react";
import { api } from "../api";
import { clearModelCache } from "./ModelSelect";

export interface Conn {
  id: number;
  kind: string;
  label: string;
  kind_label: string;
  base_url: string;
  shared: boolean;
  has_secret: boolean;
  account: string;
  signed_in: boolean;
  region: string;
  models: string[];
  context: number;
  auth: string;
}
interface Kind { kind: string; label: string; personal_only: boolean; shared_only: boolean; web_search: boolean }

const KIND_HELP: Record<string, string> = {
  hatz: "Your Hatz AI tenant's API key. Every model enabled for the tenant is available.",
  anthropic: "An API key from the Claude Console (console.anthropic.com), billed to that account.",
  openai: "An API key from platform.openai.com, billed to that account.",
  openrouter: "An API key from openrouter.ai. Only models that support tool calls are listed.",
  chatgpt: "Uses your own ChatGPT Plus or Pro plan through OpenAI's Sign in with ChatGPT. Usage counts against your plan.",
  custom: "Any server that speaks the OpenAI Chat Completions API: Ollama, vLLM, LM Studio, LiteLLM, llama.cpp or a company gateway. The model must support tool calls for the agent to run commands.",
  bedrock: "Models in your AWS account through Bedrock's Converse API. Use a Bedrock API key, or an IAM access key allowed bedrock:InvokeModel, bedrock:ListFoundationModels and bedrock:ListInferenceProfiles.",
};
export const KIND_LABEL: Record<string, string> = {
  hatz: "Hatz AI", anthropic: "Anthropic API", openai: "OpenAI API", openrouter: "OpenRouter", chatgpt: "ChatGPT plan",
  custom: "Local / custom (OpenAI-compatible)", bedrock: "AWS Bedrock",
};
const CUSTOM_PRESETS: [string, string][] = [
  ["Ollama", "http://ollama-host:11434/v1"], ["vLLM", "http://vllm-host:8000/v1"],
  ["LM Studio", "http://lmstudio-host:1234/v1"], ["LiteLLM", "http://litellm-host:4000/v1"],
];

/** Sign in with ChatGPT: OpenAI only allows a local 127.0.0.1 callback, so the person pastes it back. */
function ChatGptSignIn({ conn, onDone }: { conn: Conn; onDone: () => void }) {
  const [url, setUrl] = useState("");
  const [started, setStarted] = useState(false);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const start = async () => {
    setErr("");
    const r = await api(`/api/providers/connections/${conn.id}/chatgpt/start`, { method: "POST" });
    window.open(r.url, "_blank", "noopener");
    setStarted(true);
  };
  const finish = async () => {
    setBusy(true);
    setErr("");
    try {
      await api(`/api/providers/connections/${conn.id}/chatgpt/finish`, { body: { url } });
      clearModelCache();
      onDone();
    } catch (e: any) {
      setErr(e.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="card inset">
      {!started ? (
        <div className="row gap wrap">
          <span className="small grow">{conn.signed_in ? `Signed in${conn.account ? ` as ${conn.account}` : ""}.` : "Not signed in yet."}</span>
          <button className="btn primary small" onClick={start}>{conn.signed_in ? "Sign in again" : "Continue with ChatGPT"}</button>
        </div>
      ) : (
        <>
          <ol className="small steps">
            <li>Sign in to ChatGPT in the tab that opened and approve Tether.</li>
            <li>The tab then tries to open <code>127.0.0.1:1455</code> and shows an error. That's expected.</li>
            <li>Copy the whole address from that tab's address bar and paste it here.</li>
          </ol>
          <div className="row gap">
            <input className="grow" placeholder="http://127.0.0.1:1455/auth/callback?code=…" value={url} onChange={(e) => setUrl(e.target.value)} />
            <button className="btn primary" disabled={!url || busy} onClick={finish}>{busy ? "Finishing…" : "Finish sign-in"}</button>
          </div>
          <div className="muted small">Manage your plan's usage at chatgpt.com/settings/usage.</div>
        </>
      )}
      {err && <div className="error small">{err}</div>}
    </div>
  );
}

export function Connections({ scope, kinds }: { scope: "shared" | "personal"; kinds: string[] }) {
  const [list, setList] = useState<Conn[]>([]);
  const [edit, setEdit] = useState<any>(null);
  const [err, setErr] = useState("");
  const [test, setTest] = useState<Record<number, string>>({});
  const load = () => api<Conn[]>(`/api/providers/connections?scope=${scope}`).then(setList);
  useEffect(() => { load(); }, [scope]);

  const save = async () => {
    setErr("");
    try {
      const body = {
        scope, kind: edit.kind, label: edit.label || "", api_key: edit.api_key || "", base_url: edit.base_url || "",
        models: String(edit.models_text ?? "").split(/[\n,]/).map((m) => m.trim()).filter(Boolean),
        context_window: Number(edit.context) || 0, region: edit.region || "",
        aws_access_key_id: edit.aws_access_key_id || "", aws_secret_access_key: edit.aws_secret_access_key || "",
        aws_session_token: edit.aws_session_token || "",
      };
      const r = await api<Conn>(edit.id ? `/api/providers/connections/${edit.id}` : "/api/providers/connections",
        { method: edit.id ? "PUT" : "POST", body });
      clearModelCache();
      setEdit(r.kind === "chatgpt" && !edit.id ? null : null);
      await load();
      if (r.kind !== "chatgpt") runTest(r.id);
    } catch (e: any) {
      setErr(e.message);
    }
  };
  const runTest = async (id: number) => {
    setTest((t) => ({ ...t, [id]: "Testing…" }));
    try {
      const r = await api(`/api/providers/connections/${id}/test`, { method: "POST" });
      setTest((t) => ({ ...t, [id]: `OK: ${r.models} models` }));
    } catch (e: any) {
      setTest((t) => ({ ...t, [id]: e.message }));
    }
  };

  return (
    <>
      {!list.length && <div className="card muted small">No {scope === "shared" ? "shared" : "personal"} connections yet.</div>}
      {list.map((c) => (
        <div key={c.id} className="card">
          <div className="row gap wrap">
            <b>{c.label}</b>
            <span className="pill">{c.kind_label}</span>
            {c.kind === "chatgpt"
              ? <span className={"pill " + (c.signed_in ? "green" : "warn")}>{c.signed_in ? `signed in${c.account ? ` · ${c.account}` : ""}` : "sign-in needed"}</span>
              : c.kind === "custom" && !c.has_secret ? <span className="pill">no key</span>
              : c.kind === "bedrock" ? <span className="pill green">{c.auth === "api_key" ? "API key stored" : "access keys stored"}</span>
              : <span className="pill green">key stored</span>}
            {c.region && <span className="muted small mono">{c.region}</span>}
            {c.base_url && <span className="muted small mono">{c.base_url}</span>}
            <span className="grow" />
            {test[c.id] && <span className={"small " + (test[c.id].startsWith("OK") ? "ok" : test[c.id] === "Testing…" ? "muted" : "danger-text")}>{test[c.id]}</span>}
            {c.signed_in && <button className="btn ghost small" onClick={() => runTest(c.id)}>Test</button>}
            {c.kind !== "chatgpt" && <button className="btn ghost small" onClick={() => setEdit({ ...c, api_key: "", models_text: (c.models || []).join("\n"),
              bedrock_auth: c.auth || "api_key" })}>Edit</button>}
            <button className="btn ghost small danger-text" onClick={async () => {
              if (!confirm(`Remove ${c.label}? Chats using it switch to another connection.`)) return;
              await api(`/api/providers/connections/${c.id}`, { method: "DELETE" });
              clearModelCache();
              load();
            }}>Remove</button>
          </div>
          {c.kind === "chatgpt" && <ChatGptSignIn conn={c} onDone={load} />}
        </div>
      ))}
      <div className="row gap">
        <button className="btn primary" disabled={!kinds.length} onClick={() => { setErr(""); setEdit({ kind: kinds[0], bedrock_auth: "api_key" }); }}>+ Add connection</button>
        {!kinds.length && <span className="muted small">No providers are allowed for you. Ask an admin.</span>}
      </div>

      {edit && (
        <div className="modal-bg" onClick={() => setEdit(null)}>
          <div className="modal" onClick={(e) => e.stopPropagation()}>
            <h3>{edit.id ? `Edit ${edit.label}` : "Add a model connection"}</h3>
            {!edit.id && (
              <label>Provider
                <select value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })}>
                  {kinds.map((k) => <option key={k} value={k}>{KIND_LABEL[k] || k}</option>)}
                </select>
              </label>
            )}
            <div className="muted small">{KIND_HELP[edit.kind]}</div>
            <label>Name<input value={edit.label || ""} onChange={(e) => setEdit({ ...edit, label: e.target.value })} placeholder={KIND_LABEL[edit.kind]} /></label>
            {edit.kind === "custom" && (
              <>
                <label>Server address (up to and including /v1)
                  <input className="mono" value={edit.base_url || ""} onChange={(e) => setEdit({ ...edit, base_url: e.target.value })} placeholder="http://ollama-host:11434/v1" />
                </label>
                <div className="row gap wrap small"><span className="muted">Usual addresses:</span>
                  {CUSTOM_PRESETS.map(([n, u]) => <button key={n} type="button" className="btn ghost small" onClick={() => setEdit({ ...edit, base_url: u, label: edit.label || n })}>{n}</button>)}
                </div>
                <div className="muted small">Tether's server makes these requests, so the address must be reachable from it, not from your browser. Inside Docker, <code>localhost</code> is the container itself.</div>
              </>
            )}
            {edit.kind === "bedrock" && (
              <>
                <label>AWS region<input className="mono" value={edit.region || ""} onChange={(e) => setEdit({ ...edit, region: e.target.value })} placeholder="us-east-1" /></label>
                <div className="seg" role="radiogroup" aria-label="Bedrock sign-in">
                  {[["api_key", "Bedrock API key"], ["keys", "IAM access key"]].map(([v, l]) => (
                    <button key={v} type="button" role="radio" aria-checked={edit.bedrock_auth === v} className={edit.bedrock_auth === v ? "on" : ""}
                      onClick={() => setEdit({ ...edit, bedrock_auth: v })}>{l}</button>
                  ))}
                </div>
                {edit.bedrock_auth === "keys" ? (
                  <>
                    <label>Access key ID{edit.id ? " (blank keeps the stored keys)" : ""}<input className="mono" autoComplete="off" value={edit.aws_access_key_id || ""} onChange={(e) => setEdit({ ...edit, aws_access_key_id: e.target.value })} /></label>
                    <label>Secret access key<input type="password" autoComplete="off" value={edit.aws_secret_access_key || ""} onChange={(e) => setEdit({ ...edit, aws_secret_access_key: e.target.value })} /></label>
                    <label>Session token (only for temporary credentials)<input type="password" autoComplete="off" value={edit.aws_session_token || ""} onChange={(e) => setEdit({ ...edit, aws_session_token: e.target.value })} /></label>
                  </>
                ) : (
                  <label>Bedrock API key{edit.id ? " (blank keeps the stored key)" : ""}
                    <input type="password" autoComplete="off" value={edit.api_key || ""} onChange={(e) => setEdit({ ...edit, api_key: e.target.value })} />
                  </label>
                )}
              </>
            )}
            {edit.kind !== "chatgpt" && edit.kind !== "bedrock" && (
              <label>API key{edit.kind === "custom" ? " (optional; most local servers need none)" : ""}{edit.id ? " (blank keeps the stored key)" : ""}
                <input type="password" autoComplete="off" value={edit.api_key || ""} onChange={(e) => setEdit({ ...edit, api_key: e.target.value })} />
              </label>
            )}
            {(edit.kind === "custom" || edit.kind === "bedrock") && (
              <div className="grid2">
                <label>Models (optional, one per line)
                  <textarea rows={3} className="mono" value={edit.models_text || ""} onChange={(e) => setEdit({ ...edit, models_text: e.target.value })}
                    placeholder={edit.kind === "custom" ? "qwen3:32b" : "us.anthropic.claude-sonnet-4-5-20250929-v1:0"} />
                  <span className="muted small">Listed first. Needed only if the {edit.kind === "custom" ? "server" : "account"} can't list its own models.</span>
                </label>
                <label>Context window (tokens)
                  <input type="number" min={0} value={edit.context || ""} onChange={(e) => setEdit({ ...edit, context: e.target.value })} placeholder={edit.kind === "custom" ? "32768" : "auto"} />
                  <span className="muted small">{edit.kind === "custom" ? "Match the server's setting (Ollama: num_ctx, vLLM: --max-model-len). Older output is trimmed to fit." : "Claude and Nova are known; other models use this, or 32768."}</span>
                </label>
              </div>
            )}
            {scope === "shared" && edit.kind !== "chatgpt" && edit.kind !== "custom" && edit.kind !== "bedrock" && (
              <label>Base URL (optional: a different region or an OpenAI-compatible gateway)
                <input value={edit.base_url || ""} onChange={(e) => setEdit({ ...edit, base_url: e.target.value })} placeholder="Leave blank for the provider's own address" />
              </label>
            )}
            {edit.kind === "chatgpt" && <div className="small">After adding it, use <b>Continue with ChatGPT</b> to sign in.</div>}
            <div className="muted small">Keys are stored encrypted and never shown again.</div>
            {err && <div className="error">{err}</div>}
            <div className="row gap">
              <button className="btn primary" onClick={save}>{edit.id ? "Save" : "Add"}</button>
              <button className="btn ghost" onClick={() => setEdit(null)}>Cancel</button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}

/** Admin: shared connection for everyone, or each person brings their own from an allowed list. */
export function ProvidersAdmin() {
  const [p, setP] = useState<{ mode: string; allowed: string[]; kinds: Kind[] } | null>(null);
  const [msg, setMsg] = useState("");
  const load = () => api("/api/admin/providers").then(setP);
  useEffect(() => { load(); }, []);
  if (!p) return <div className="muted">Loading…</div>;
  const save = async (next: { mode: string; allowed: string[] }) => {
    setMsg("");
    try {
      setP(await api("/api/admin/providers", { method: "PUT", body: next }));
      clearModelCache();
      setMsg("Saved.");
      setTimeout(() => setMsg(""), 2000);
    } catch (e: any) {
      setMsg(e.message);
    }
  };
  const sharedKinds = p.kinds.filter((k) => !k.personal_only).map((k) => k.kind);
  const personalKinds = p.kinds.filter((k) => !k.shared_only);
  return (
    <>
      <div className="card">
        <h3>Who provides the models</h3>
        <label className="radio"><input type="radio" checked={p.mode === "shared"} onChange={() => save({ ...p, mode: "shared" })} />
          <span><b>Shared connection</b><br /><span className="muted small">Everyone uses the connections you add below. Usage is billed to your organization's key.</span></span>
        </label>
        <label className="radio"><input type="radio" checked={p.mode === "personal"} onChange={() => save({ ...p, mode: "personal" })} />
          <span><b>Each person brings their own</b><br /><span className="muted small">People add their own key or plan under Settings. Shared connections are not used.</span></span>
        </label>
        {p.mode === "personal" && (
          <div className="card inset">
            <div className="small">Providers people may connect:</div>
            <div className="row gap wrap">
              {personalKinds.map((k) => (
                <label key={k.kind} className="check">
                  <input type="checkbox" checked={p.allowed.includes(k.kind)} onChange={(e) =>
                    save({ mode: p.mode, allowed: e.target.checked ? [...p.allowed, k.kind] : p.allowed.filter((x) => x !== k.kind) })} />
                  {k.label}
                </label>
              ))}
            </div>
          </div>
        )}
        <div className="muted small">Local / custom and AWS Bedrock connections are shared only: they reach servers on your network or your AWS account, so only admins add them, and they apply in Shared mode. Web search is only available on Hatz AI and Anthropic API connections. Claude.ai (Pro/Max) plans can't be used: Anthropic doesn't allow third-party apps to sign in with them.</div>
        {msg && <div className={msg === "Saved." ? "ok small" : "error small"}>{msg}</div>}
      </div>
      <h3>Shared connections</h3>
      {p.mode === "personal" && <div className="muted small">Not in use while each person brings their own.</div>}
      <Connections scope="shared" kinds={sharedKinds} />
    </>
  );
}
