import type { SessionMessageInfo } from "@opencode-ai/client/promise"
import type { Message, Part } from "@opencode-ai/sdk/v2"
import { compareMessages, sessionMessagePartID } from "@/utils/session-message"

export function feedMessages(messages: Message[]) {
  return [...new Map(messages.map((message) => [message.id, message])).values()].sort(compareMessages)
}

export function feedParts(message: Message, parts: Part[], source?: SessionMessageInfo): Part[] {
  const visible = parts.filter((part) => !["patch", "step-start", "step-finish"].includes(part.type))
  if (source?.type !== "assistant") return visible
  // V2's projected IDs group text and reasoning by type; lexical ID order is
  // not execution order. The durable content sequence is authoritative.
  const ordinals = { text: 0, reasoning: 0 }
  const position = new Map(source.content.map((content, index) => [
    content.type === "text" || content.type === "reasoning"
      ? sessionMessagePartID(message.id, content.type, ordinals[content.type]++)
      : content.id,
    index,
  ]))
  return visible.toSorted((a, b) => (position.get(a.id) ?? Infinity) - (position.get(b.id) ?? Infinity))
}

// Thinking and prose bound each tool group. Delegation retains its own card.
export function contextGroups(parts: Part[]): Part[][] {
  return parts.reduce<Part[][]>((groups, part) => {
    const context = (value: Part) => value.type === "tool" && !["task", "todowrite", "todoread"].includes(value.tool)
    const previous = groups.at(-1)
    if (context(part) && previous?.every(context)) previous.push(part)
    else groups.push([part])
    return groups
  }, [])
}
