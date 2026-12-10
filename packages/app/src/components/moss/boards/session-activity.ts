import type { Message, Part } from "@opencode-ai/sdk/v2"

export function workingDescendant(
  sessions: readonly { id: string; parentID?: string }[],
  sessionID: string,
  working: (id: string) => boolean,
) {
  const children = new Map<string, string[]>()
  for (const session of sessions) {
    if (!session.parentID) continue
    const list = children.get(session.parentID) ?? []
    list.push(session.id)
    children.set(session.parentID, list)
  }
  const seen = new Set([sessionID])
  const pending = [sessionID]
  for (const id of pending) {
    for (const child of children.get(id) ?? []) {
      if (seen.has(child)) continue
      seen.add(child)
      if (working(child)) return true
      pending.push(child)
    }
  }
  return false
}
export function sessionIdling(messages: readonly Message[], parts: Record<string, Part[] | undefined>) {
  const last = messages.at(-1)
  return !!last && last.role === "assistant" && !!parts[last.id]?.some(part => part.type === "tool" && part.tool === "idle" && part.state.status === "running")
}

export function sessionWaitingForTask(messages: readonly Message[], parts: Record<string, Part[] | undefined>) {
  const last = messages.at(-1)
  return !!last && last.role === "assistant" && !!parts[last.id]?.some(part =>
    part.type === "tool" && part.tool === "task" && ["pending", "running"].includes(part.state.status))
}

