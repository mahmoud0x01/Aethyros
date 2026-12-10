import { expect, test } from "bun:test"
import type { AssistantMessage, ToolPart, UserMessage } from "@opencode-ai/sdk/v2"
import { elapsedSeconds, partActive, taskModel, taskMessages, taskChildActive, taskCancelled, taskSessionID, toolOutput, toolPresentation } from "./activity-model"
const message: AssistantMessage = {
  id: "a",
  sessionID: "s",
  role: "assistant",
  agent: "build",
  mode: "build",
  parentID: "u",
  modelID: "parent",
  providerID: "p",
  path: { cwd: "/", root: "/" },
  cost: 0,
  tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } },
  time: { created: 1 },
}
const user: UserMessage = {
  id: "input", sessionID: "child", role: "user", agent: "researcher", model: { providerID: "p", modelID: "launch" }, time: { created: 2 },
}
const parts = { input: [{ id: "input_text", messageID: "input", sessionID: "child", type: "text" as const, text: "Inspect files" }] }
const task: ToolPart = {
  id: "t",
  messageID: "a",
  sessionID: "s",
  type: "tool",
  tool: "task",
  callID: "c",
  state: {
    status: "running",
    input: { subagent_type: "researcher", prompt: "Inspect files" },
    metadata: { sessionId: "child", model: { providerID: "p", modelID: "launch" } },
    time: { start: 2 },
  },
}
test("resolved launch model is only a fallback to actual child execution", () => {
  expect(taskModel(task, [])?.modelID).toBe("launch")
  expect(taskModel(task, [{ role: "assistant", modelID: "actual", providerID: "different" }])).toEqual({
    modelID: "actual",
    providerID: "different",
  })
  expect(taskSessionID(task)).toBe("child")
})
test("old unfinished parts never animate simply because another run is active", () => {
  expect(partActive(task, message, "a", true)).toBe(true)
  expect(partActive(task, message, "new", true)).toBe(false)
  expect(partActive(task, message, "a", false)).toBe(false)
  expect(partActive(task, { ...message, time: { created: 1, completed: 4 } }, "a", true)).toBe(false)
})
test("uses real tool output, preserves failures and maps activity states", () => {
  expect(
    toolOutput({ ...task, state: { status: "error", input: {}, error: "tool failed", time: { start: 1, end: 2 } } }),
  ).toBe("tool failed")
  expect(toolPresentation("edit").orb).toBe("shaping")
  expect(toolPresentation("unknown_mcp").icon).toBe("globe")
  expect(toolPresentation("custom").icon).toBe("layers")
  expect(elapsedSeconds(1000, 5000)).toBe(4)
  expect(elapsedSeconds(5000, 1000)).toBeUndefined()
})

test("reused child launch does not change an earlier task identity or report", () => {
  const messages = [
    user,
    { ...message, id: "old", time: { created: 1 }, modelID: "old" },
    { ...message, id: "this", time: { created: 3, completed: 4 }, modelID: "this" },
    { ...message, id: "next", time: { created: 7 }, modelID: "next" },
  ]
  expect(taskMessages(task, messages, 7, parts).map((item) => item.id)).toEqual(["input", "this"])
  expect(taskModel(task, taskMessages(task, messages, 7, parts))?.modelID).toBe("this")
  const completed = { ...task, state: { ...task.state, status: "completed" as const, input: { prompt: "Inspect files" }, title: "done", metadata: {}, output: "report", time: { start: 2, end: 4 } } }
  expect(taskMessages(completed, messages, undefined, parts).map((item) => item.id)).toEqual(["input", "this"])
})
test("background wrapper end is not the child execution boundary", () => {
  const background = { ...task, state: { ...task.state, status: "completed" as const, input: { prompt: "Inspect files" }, title: "launched", metadata: { background: true }, output: "started", time: { start: 2, end: 3 } } }
  expect(taskMessages(background, [user, { ...message, time: { created: 5 } }], undefined, parts)).toHaveLength(2)
  expect(taskCancelled({ ...task, state: { status: "error", input: {}, error: "Task cancelled", time: { start: 1, end: 2 } } })).toBe(true)
  expect(taskCancelled({ ...task, state: { status: "error", input: {}, error: "Authentication failed", time: { start: 1, end: 2 } } })).toBe(false)
})

test("direct child continuation cannot replace a background launch model or report", () => {
  const background = { ...task, state: { ...task.state, status: "completed" as const, input: { prompt: "Inspect files" }, title: "launched", metadata: { background: true, model: { modelID: "launch" } }, output: "started", time: { start: 2, end: 3 } } }
  const messages = [user, { ...message, id: "first", time: { created: 4 }, modelID: "first" }, { ...user, id: "direct", time: { created: 5 } }, { ...message, id: "later", time: { created: 6 }, modelID: "later" }]
  const scoped = taskMessages(background, messages, undefined, parts)
  expect(scoped.map((message) => message.id)).toEqual(["input", "first"])
  expect(taskModel(background, scoped)?.modelID).toBe("first")
  expect(taskMessages(background, messages.slice(3), undefined, parts)).toEqual([])
  expect(taskModel(background, taskMessages(background, messages.slice(3), undefined, parts))?.modelID).toBe("launch")
})

test("missing launch input cannot adopt a loaded direct continuation", () => {
  const messages = [{ ...user, id: "direct", time: { created: 8 } }, { ...message, id: "unrelated", time: { created: 9 }, modelID: "different" }]
  const direct = { direct: [{ ...parts.input[0], messageID: "direct", text: "A new user request" }] }
  expect(taskMessages(task, messages, undefined, direct)).toEqual([])
  expect(taskModel(task, taskMessages(task, messages, undefined, direct))?.modelID).toBe("launch")
  expect(taskMessages(task, [user, message])).toEqual([])
})

test("exact launch ownership survives an augmented consultant brief and paginated history", () => {
  const launch = { ...task, state: { ...task.state, metadata: { inputMessageID: user.id } } }
  const augmented = { input: [{ ...parts.input[0], text: "Consultant instructions\n\nInspect files\n\nReturn a verdict" }] }
  const answer = { ...message, id: "consultant", time: { created: 4 }, modelID: "actual-consultant" }
  expect(taskMessages(launch, [user, answer], undefined, augmented).map(row => row.id)).toEqual(["input", "consultant"])
  expect(taskMessages(launch, [answer], undefined, {}, true).map(row => row.id)).toEqual(["consultant"])
  expect(taskMessages(launch, [answer], undefined, {}, false)).toEqual([])
  expect(taskMessages(launch, [answer], 8, {}, true)).toEqual([])
})

test("child compaction and synthetic continuation preserve task identity and live status independently of parent", () => {
  const compact = { ...user, id: "compact", time: { created: 5 } }
  const resume = { ...user, id: "resume", time: { created: 7 } }
  const direct = { ...user, id: "direct", time: { created: 9 } }
  const timeline = [user, { ...message, id: "before", time: { created: 3, completed: 4 } }, compact,
    { ...message, id: "summary", time: { created: 6, completed: 7 } }, resume,
    { ...message, id: "after", time: { created: 8 } }, direct, { ...message, id: "unrelated", time: { created: 10 } }]
  const loaded = { ...parts,
    compact: [{ id: "compact_part", messageID: "compact", sessionID: "child", type: "compaction" as const, auto: true }],
    resume: [{ ...parts.input[0], messageID: "resume", synthetic: true, text: "Continue the task" }],
    direct: [{ ...parts.input[0], messageID: "direct", text: "Another request" }],
  }
  const scoped = taskMessages(task, timeline, undefined, loaded)
  expect(scoped.map(row => row.id)).toEqual(["input", "before", "compact", "summary", "resume", "after"])
  expect(taskChildActive(task, scoped, "after", true)).toBe(true)
  expect(taskChildActive(task, scoped, "after", false)).toBe(false)
  expect(taskChildActive(task, scoped, "unrelated", true)).toBe(false)
  expect(taskChildActive(task, scoped, "after", true, 9)).toBe(false)
})
