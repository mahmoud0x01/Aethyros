// Route → moss board payload mapping. Pure path parsing (no context access) so
// the shell, the debug navpill and board headers all agree on which board the
// active route renders and whether it is a full board that hides .ses/.side
// (mock FULL: home, draft, plus the state-driven splash/start/status boards).
export type MossBoardName = "home" | "draft" | "session"

export type MossBoardState = {
  name: MossBoardName
  full: boolean
}

export function mossBoardState(pathname: string): MossBoardState {
  // /server/:key/session/:id then /:dir/session/:id? then /:dir/session (draft
  // being created); anything else known is home or the draft route.
  const parts = pathname.split("/").filter(Boolean)
  if (parts.length > 0 && parts[0] === "new-session") return { name: "draft", full: true }
  if (parts.length > 0 && parts[0] === "server") return { name: "session", full: false }
  if (parts.length >= 2 && parts[1] === "session") return { name: "session", full: false }
  if (parts.length === 0) return { name: "home", full: true }
  // Unknown paths map to the session area so nothing foreign renders as a full
  // board; under moss only the routes above exist in practice.
  return { name: "session", full: false }
}
