import type { Message, Part } from "@opencode-ai/sdk/v2"
import stripAnsi from "strip-ansi"

export type PreviewLine = { id: string; text: string; kind: string }

// Bound both history traversal and output parsing on every streaming delta.
export function taskLivePreview(
  messages: Message[],
  parts: Record<string, Part[]>,
  accum?: Record<string, string>,
): PreviewLine[] {
  const lines: PreviewLine[] = []
  for (let m = messages.length - 1; m >= Math.max(0, messages.length - 20) && lines.length < 10; m--) {
    if (messages[m].role !== "assistant") continue
    const list = parts[messages[m].id] ?? []
    for (let p = list.length - 1; p >= Math.max(0, list.length - 20) && lines.length < 10; p--) {
      const part = list[p]
      const text =
        part.type === "text" || part.type === "reasoning"
          ? (accum?.[part.id] ?? part.text)
          : part.type === "tool"
            ? [
                part.tool,
                "title" in part.state ? part.state.title : "",
                "output" in part.state ? part.state.output.slice(-4000) : "",
              ]
                .filter(Boolean)
                .join("\n")
            : ""
      const tail = stripAnsi(text.slice(-4000)).replace(/\r\n?/g, "\n").split("\n")
      for (let i = tail.length - 1; i >= 0 && lines.length < 10; i--) {
        const value = tail[i].trim()
        if (!value || (i === 0 && tail.length > 1 && text.length > 4000)) continue
        // Identity remains stable as the newest line receives tokens.
        lines.unshift({
          id: i === tail.length - 1 ? `${part.id}:stream` : `${part.id}:${value}`,
          text: value.slice(0, 600),
          kind: part.type,
        })
      }
    }
  }
  return lines
}
