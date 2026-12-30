export class ApiError extends Error {
  status: number;
  constructor(status: number, message: string) {
    super(message);
    this.status = status;
  }
}

export async function api<T = any>(path: string, opts: { method?: string; body?: unknown } = {}): Promise<T> {
  // Only this server's own API: a path built from data can never point the request elsewhere.
  const route = path.split("?")[0];
  if (!route.startsWith("/api/") || route.includes("..") || route.includes("//")) throw new ApiError(400, "Bad API path");
  const res = await fetch(path, {
    method: opts.method || (opts.body !== undefined ? "POST" : "GET"),
    headers: opts.body !== undefined ? { "Content-Type": "application/json" } : undefined,
    body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    credentials: "same-origin",
  });
  if (res.status === 401 && !path.endsWith("/login")) {
    window.dispatchEvent(new Event("hz-unauthorized"));
  }
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const j = await res.json();
      msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? j);
    } catch {}
    throw new ApiError(res.status, msg);
  }
  return res.json();
}

export function wsUrl(path: string) {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}`;
}

export type Mode = "approve" | "auto" | "readonly";

export interface Host {
  id: number;
  name: string;
  address: string;
  tags: string;
  notes: string;
  default_mode: Mode | null;
  last_info: Record<string, any> | null;
  last_seen: number | null;
  connected: boolean;
}

export interface LiveSession {
  host_id: number;
  name: string;
  info: Record<string, any>;
  connected_at: number;
  last_used: number;
  busy: boolean;
  started_by: string;
  peer: string;
  idle_minutes: number; // 0: stays open until ended, and the two below are null
  idle_closes_at: number | null;
  max_closes_at: number | null;
  now: number;
}

export const fmtDur = (s: number) => {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
  return h >= 48 ? `${Math.floor(h / 24)}d ${h % 24}h` : h ? `${h}h ${m}m` : `${m}:${String(sec).padStart(2, "0")}`;
};
export interface Model {
  name: string;
  display_name?: string;
  developer?: string;
  max_tokens?: number;
  vision?: boolean;
}

export interface Conversation {
  id: number;
  title: string;
  created_by?: string | null;
  model: string;
  mode: Mode;
  host_id: number | null; // the first attached server
  host_name?: string | null;
  host_ids?: number[];
  host_names?: string[];
  ticket?: string;
  summary_count?: number;
  web_search?: number | boolean;
  connection_id?: number | null;
  owner?: string | null;
  mine?: boolean;
  updated_at: number;
  running?: boolean;
  waiting?: boolean; // an approval is open
}

export const fmtTime = (ts: number) =>
  new Date(ts * 1000).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
