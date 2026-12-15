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
  has_api_key: boolean;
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
  viewer: "Sees conversations, sessions, dashboards and the audit log. Can't run anything.",
  operator: "Chats with the agent, approves commands, uses the console, connects servers and runs workflows.",
  admin: "Everything, plus users, settings, MCP servers and workflow editing.",
};
