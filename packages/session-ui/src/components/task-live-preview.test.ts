import { expect, test } from "bun:test"
import type { Message, Part } from "@opencode-ai/sdk/v2"
import { taskLivePreview } from "./task-live-preview"

const assistant = { id: "msg_a", role: "assistant" } as Message
const user = { id: "msg_u", role: "user" } as Message
const text = (id: string, value: string) => ({ id, type: "text", text: value }) as Part

test("retains only the newest ten real lines and never echoes the child's input", () => {
  const output = Array.from({ length: 24 }, (_, i) => `line ${i}`).join("\n")
  const result = taskLivePreview([user, assistant], {
    msg_u: [text("p_u", "private child instruction")],
    msg_a: [text("p_a", output)],
  })
  expect(result).toHaveLength(10)
  expect(result.map((line) => line.text)).toEqual(Array.from({ length: 10 }, (_, i) => `line ${i + 14}`))
})
test("uses live accumulated tokens and includes actual tool output in chronological order", () => {
  const tool = {
    id: "p_tool",
    type: "tool",
    tool: "filesystem_list_directory",
    state: { status: "completed", title: "Files", output: "a.ts\nb.ts" },
  } as Part
  const result = taskLivePreview([assistant], { msg_a: [tool, text("p_a", "stale")] }, { p_a: "latest streamed text" })
  expect(result.map((line) => line.text)).toEqual([
    "filesystem_list_directory",
    "Files",
    "a.ts",
    "b.ts",
    "latest streamed text",
  ])
})
test("handles empty output and bounds oversized lines without leaking control sequences", () => {
  expect(taskLivePreview([], {})).toEqual([])
  const result = taskLivePreview([assistant], { msg_a: [text("p_a", "\x1b[31m" + "x".repeat(800) + "\x1b[0m")] })
  expect(result[0].text).toBe("x".repeat(600))
})
