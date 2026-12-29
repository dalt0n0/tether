import { createContext, useCallback, useContext, useEffect, useState } from "react";
import type { ChatActivity } from "./activity";
import { api, type Conversation } from "./api";

interface Chats { list: Conversation[]; reload: () => Promise<void> }

/** Your chats, for the sidebar on every page. */
export const ChatsContext = createContext<Chats>({ list: [], reload: async () => {} });
export const useChats = () => useContext(ChatsContext);

export function useChatList(enabled: boolean, activity: Record<number, ChatActivity>): Chats {
  const [list, setList] = useState<Conversation[]>([]);
  const reload = useCallback(async () => {
    if (enabled) await api<Conversation[]>("/api/conversations").then(setList).catch(() => {});
  }, [enabled]);
  // A chat that starts, waits or ends (here, in another tab or from a workflow) moves in the list.
  const moved = Object.entries(activity).map(([id, c]) => id + c.state).join();
  useEffect(() => { reload(); }, [reload, moved]);
  return { list, reload };
}

/** What a chat is doing: the live feed's word once it is connected, else what the list was loaded with. */
export function stateOf(c: Conversation, activity: { ready: boolean; chats: Record<number, ChatActivity> }) {
  return activity.chats[c.id]?.state ?? (activity.ready ? undefined : c.waiting ? "waiting" : c.running ? "running" : undefined);
}
