import { expect, test } from "bun:test"
import { workingDescendant, sessionIdling, sessionWaitingForTask } from "./session-activity"
import type { Message, Part } from "@opencode-ai/sdk/v2"

test("waiting propagates from nested children but not unrelated sessions or the parent itself", () => {
  const sessions = [{ id: "parent" }, { id: "child", parentID: "parent" }, { id: "nested", parentID: "child" }, { id: "other" }]
  expect(workingDescendant(sessions, "parent", id => id === "nested")).toBe(true)
  expect(workingDescendant(sessions, "parent", id => id === "other")).toBe(false)
  expect(workingDescendant(sessions, "parent", id => id === "parent")).toBe(false)
  expect(workingDescendant(sessions, "parent", () => false)).toBe(false)
})

test("malformed cycles cannot keep activity traversal running", () => {
  expect(workingDescendant([{ id: "parent", parentID: "child" }, { id: "child", parentID: "parent" }], "parent", () => false)).toBe(false)
})

test("only a running idle call on the latest assistant turn bypasses queuing", () => {
  const messages = [{ id: "assistant", role: "assistant" }] as Message[]
  const parts = { assistant: [{ type: "tool", tool: "idle", state: { status: "running" } }] as Part[] }
  expect(sessionIdling(messages, parts)).toBe(true)
  expect(sessionIdling([...messages, { id: "new_user", role: "user" } as Message], parts)).toBe(false)
  expect(sessionIdling(messages, { assistant: [{ type: "tool", tool: "idle", state: { status: "completed" } }] as Part[] })).toBe(false)
})

test("foreground delegation bypasses queuing so a user message can release the parent wait", () => {
  const messages = [{ id: "assistant", role: "assistant" }] as Message[]
  const parts = { assistant: [{ type: "tool", tool: "task", state: { status: "running" } }] as Part[] }
  expect(sessionWaitingForTask(messages, parts)).toBe(true)
  expect(sessionWaitingForTask([...messages, { id: "new_user", role: "user" } as Message], parts)).toBe(false)
  expect(sessionWaitingForTask(messages, { assistant: [{ type: "tool", tool: "task", state: { status: "completed" } }] as Part[] })).toBe(false)
})
