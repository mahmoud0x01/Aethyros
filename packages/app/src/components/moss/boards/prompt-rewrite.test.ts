import { expect, test } from "bun:test"
import type { Prompt } from "@/context/prompt"
import { PromptRewriteError, rewriteDraft } from "./prompt-rewrite"

const prompt: Prompt = [
  { type: "text", content: "Fix ", start: 0, end: 4 },
  { type: "file", content: "@src/a.ts", start: 4, end: 13, path: "src/a.ts" },
  { type: "text", content: " please", start: 13, end: 20 },
]
const plain = (value: Prompt) => value.map((part) => ("content" in part ? part.content : "")).join("")

test("rewriteDraft reconstructs contiguous positions from a mention-preserving rewrite", () => {
  const out = rewriteDraft(prompt, "Fix @src/a.ts please")
  expect(plain(out)).toBe("Fix @src/a.ts please")
  const file = out.find((part) => part.type === "file")
  expect(file).toBeDefined()
  expect(file?.start).toBe(4)
  expect(file?.end).toBe(13)
})

test("rewriteDraft follows a moved mention and keeps the file part object intact", () => {
  const out = rewriteDraft(prompt, "Please fix @src/a.ts right away")
  expect(plain(out)).toBe("Please fix @src/a.ts right away")
  const file = out.find((part) => part.type === "file")
  expect(file?.start).toBe(11)
  expect(file?.end).toBe(20)
})

test("rewriteDraft fails closed when a mention was removed", () => {
  expect(() => rewriteDraft(prompt, "Fix please")).toThrow(PromptRewriteError)
  try {
    rewriteDraft(prompt, "Fix please")
  } catch (error) {
    expect((error as PromptRewriteError).key).toBe("moss.enhance.mentionRemoved")
  }
})

test("rewriteDraft keeps image attachments after the rewritten text", () => {
  const image: Prompt = [...prompt, { type: "image", id: "img1", filename: "shot.png", mime: "image/png", blob: { id: "img1", url: "blob:img1" } }]
  const out = rewriteDraft(image, "Also @src/a.ts matters a lot")
  expect(plain(out)).toBe("Also @src/a.ts matters a lot")
  const images = out.filter((part) => part.type === "image")
  expect(images).toHaveLength(1)
  const first = images[0] as { id?: string } | undefined
  expect(first?.id).toBe("img1")
})
