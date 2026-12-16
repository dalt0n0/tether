import { createContext, useContext } from "react";

export type Role = "viewer" | "operator" | "admin";
const RANK: Record<Role, number> = { viewer: 0, operator: 1, admin: 2 };

export interface Me {
  username: string;
  display_name: string;
  role: Role;
  must_change_password: boolean;
  mfa_enabled: boolean;
  require_mfa: boolean;
  has_provider: boolean;
  provider_mode: "shared" | "personal";
  version?: string;
  [k: string]: any;
}

export const MeContext = createContext<Me | null>(null);

/** The signed-in account, and whether it has at least the given role. The server enforces the same rules. */
export function useMe() {
  const me = useContext(MeContext);
  const can = (role: Role) => !!me && RANK[me.role] >= RANK[role];
  return { me, can };
}

export const ROLE_INFO: Record<Role, string> = {
  viewer: "Signs in and sees their own dashboard. Can't run the agent or connect servers.",
  operator: "Chats with the agent, approves commands, uses the console, connects servers, and adds their own MCP servers. Their chats and sessions are private.",
  admin: "Everything, plus the admin panel: users, model providers, shared MCP servers, all sessions, usage, the audit log and sign-in settings.",
};
