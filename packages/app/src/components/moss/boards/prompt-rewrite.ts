// Pure prompt-rewrite helpers for the moss enhancement flow. UI-free so they
// stay unit-testable without a Solid runtime.
import type { Prompt } from "@/context/prompt"

// The message is an i18n key resolved at the composer boundary, so the pure
// rewrite module stays UI-free.
export class PromptRewriteError extends Error {
  constructor(readonly key: string) {
    super(key)
  }
}

export const plain = (prompt: Prompt) => prompt.map((part) => ("content" in part ? part.content : "")).join("")

export function rewriteDraft(prompt: Prompt, text: string): Prompt {
  let cursor = 0
  const result: Prompt = []
  for (const part of prompt) {
    if (part.type !== "file" && part.type !== "agent") continue
    const index = text.indexOf(part.content, cursor)
    if (index < 0) throw new PromptRewriteError("moss.enhance.mentionRemoved")
    if (index > cursor) result.push({ type: "text", content: text.slice(cursor, index), start: cursor, end: index })
    result.push({ ...part, start: index, end: index + part.content.length })
    cursor = index + part.content.length
  }
  if (cursor < text.length) result.push({ type: "text", content: text.slice(cursor), start: cursor, end: text.length })
  return [...result, ...prompt.filter((part) => part.type === "image")]
}
