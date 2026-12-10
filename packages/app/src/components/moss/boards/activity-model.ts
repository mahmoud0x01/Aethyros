import type { AssistantMessage, Message, Part, ToolPart } from "@opencode-ai/sdk/v2"
import type { OrbState } from "../orb"
import type { MossIconName } from "../icon"

export function toolPresentation(tool: string): { icon: MossIconName; orb: OrbState } {
  if (tool === "idle") return { icon: "clock", orb: "breathing" }
  if (tool === "check_agent") return { icon: "branch", orb: "searching" }
  if (/^(read|list|glob|grep|search)$/.test(tool))
    return { icon: /grep|search|glob/.test(tool) ? "search" : "file", orb: "searching" }
  if (/^(edit|write|apply_patch|patch)$/.test(tool)) return { icon: "edit", orb: "shaping" }
  if (/^(bash|shell|terminal)$/.test(tool)) return { icon: "terminal", orb: "working" }
  if (/web|fetch|mcp/.test(tool)) return { icon: "globe", orb: "searching" }
  if (tool === "task") return { icon: "branch", orb: "connecting" }
  return { icon: "layers", orb: "working" }
}

export function toolTarget(part: ToolPart) {
  const input = part.state.input
  const target = [
    input.filePath,
    input.path,
    input.command,
    input.query,
    input.pattern,
    input.url,
    input.description,
  ].find((value) => typeof value === "string" && value)
  return typeof target === "string" ? target : "title" in part.state ? (part.state.title ?? "") : ""
}

export function toolOutput(part: ToolPart) {
  if (part.state.status === "completed") return part.state.output
  if (part.state.status === "error") return part.state.error
  if (part.state.status === "running" && typeof part.state.metadata?.output === "string")
    return part.state.metadata.output
  return ""
}

export function taskSessionID(part: ToolPart) {
  const metadata = "metadata" in part.state ? part.state.metadata : undefined
  const id = metadata?.sessionId ?? part.state.input.session_id
  return typeof id === "string" && id ? id : undefined
}

// A missing end timestamp is not evidence that an old execution is still live.
export function partActive(
  part: Part,
  message: AssistantMessage,
  activeMessageID: string | undefined,
  working: boolean,
) {
  if (!working || message.id !== activeMessageID || message.time.completed || message.error) return false
  if (part.type === "reasoning") return part.time.end === undefined
  if (part.type === "text") return part.time?.end === undefined
  return part.type === "tool" && (part.state.status === "pending" || part.state.status === "running")
}

export function elapsedSeconds(start: number, end: number) {
  return Number.isFinite(start) && Number.isFinite(end) && end >= start ? Math.floor((end - start) / 1000) : undefined
}

// Task wrappers may finish before background children. Restrict identity and
// report reads to this launch, never to the latest run of a reused child.
export function taskMessages(part: ToolPart, messages: Message[], nextStart?: number, parts: Record<string, Part[]> = {}, owned = false) {
  if (!("time" in part.state)) return []
  const start = part.state.time.start
  const background = part.state.metadata?.background === true
  const end = !background && "end" in part.state.time ? part.state.time.end : undefined
  const candidates = messages.filter((message) => message.time.created >= start &&
    (end === undefined || message.time.created <= end) &&
    (nextStart === undefined || message.time.created < nextStart))
  const launchID = part.state.metadata?.inputMessageID
  const input = candidates.findIndex((message) => message.role === "user" && (typeof launchID !== "string" || message.id === launchID))
  // A later direct child prompt can be submitted outside this parent feed.
  // Without the launch input, history is incomplete: preserve launch metadata
  // rather than borrowing an unrelated execution's identity or result.
  if (input < 0) return owned && nextStart === undefined ? candidates : []
  const prompt = part.state.input.prompt
  const text = (parts[candidates[input].id] ?? []).flatMap((part) => part.type === "text" ? [part.text] : []).join("\n\n")
  // Timestamp proximity alone cannot prove that the first loaded user input
  // belongs to this launch (older history may have been evicted/paginated).
  if (typeof launchID !== "string" && (typeof prompt !== "string" || !prompt.trim() || (text !== prompt && !text.startsWith(`${prompt}\n\n`)))) return []
  // Compaction and its synthetic continuation belong to the same child run.
  // Only a real later request starts a different execution in a reused child.
  // With missing parts we cannot prove an internal continuation: keep the bound.
  const continuation = candidates.findIndex((message, index) => index > input && message.role === "user" &&
    (!(parts[message.id]?.length) || parts[message.id].some(part =>
      part.type !== "text" ? part.type !== "compaction" : !part.synthetic)))
  return candidates.slice(input, continuation < 0 ? undefined : continuation)
}

export function taskChildActive(part: ToolPart, messages: Message[], latestMessageID: string | undefined, working: boolean, nextStart?: number) {
  return nextStart === undefined && !!taskSessionID(part) && working &&
    !!latestMessageID && messages.some(message => message.id === latestMessageID)
}

export function taskCancelled(part: ToolPart) {
  return part.state.status === "error" && /\b(cancelled|canceled|aborted|interrupted)\b/i.test(part.state.error)
}

export function taskModel(part: ToolPart, messages: { role: string; providerID?: string; modelID?: string }[]) {
  const actual = messages.findLast((message) => message.role === "assistant" && !!message.modelID)
  if (actual?.modelID) return { providerID: actual.providerID, modelID: actual.modelID }
  const metadata = "metadata" in part.state ? part.state.metadata : undefined
  const model = metadata?.model
  if (!model || typeof model !== "object" || !("modelID" in model) || typeof model.modelID !== "string")
    return undefined
  return {
    modelID: model.modelID,
    providerID: "providerID" in model && typeof model.providerID === "string" ? model.providerID : undefined,
  }
}
