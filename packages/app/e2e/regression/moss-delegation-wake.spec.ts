import { expect, test } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../performance/utils/mock-server"
import { installSseTransport } from "../utils/sse-transport"

test("child activity survives parent steering and internal compaction", async ({ page }, info) => {
  const directory = "/moss/delegation-wake"
  const parent = "ses_wake_parent", child = "ses_wake_child"
  const origin = "http://127.0.0.1:3011", now = 1700000000000
  const user = (id: string, sessionID: string, created: number) => ({ id, sessionID, role: "user", agent: "build", model: { providerID: "opencode", modelID: "test" }, time: { created } })
  const assistant = (id: string, sessionID: string, parentID: string, created: number) => ({ id, sessionID, parentID, role: "assistant", agent: "build", mode: "build", modelID: "test", providerID: "opencode", path: { cwd: directory, root: directory }, cost: 0, tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } }, time: { created } })
  const text = (id: string, sessionID: string, messageID: string, value: string, synthetic = false) => ({ id, sessionID, messageID, type: "text", text: value, synthetic })
  const tool = (id: string, messageID: string) => ({ id, sessionID: child, messageID, type: "tool", tool: "read", callID: id, state: { status: "completed", input: { filePath: "/file" }, title: "Read", output: "Observed file", metadata: {}, time: { start: now + 2, end: now + 3 } } })
  const task = { id: "task_part", sessionID: parent, messageID: "parent_a", type: "tool", tool: "task", callID: "delegate", state: { status: "running", input: { description: "Review changes", prompt: "Inspect files", subagent_type: "reviewer" }, metadata: { sessionId: child }, time: { start: now } } }
  const children = [
    { info: user("child_u", child, now + 1), parts: [text("child_input", child, "child_u", "Inspect files")] },
    { info: assistant("child_a", child, "child_u", now + 2), parts: [tool("before_compaction", "child_a")] },
    { info: user("compact_u", child, now + 4), parts: [{ id: "compact", sessionID: child, messageID: "compact_u", type: "compaction", auto: true }] },
    { info: { ...assistant("summary_a", child, "compact_u", now + 5), summary: true, time: { created: now + 5, completed: now + 6 } }, parts: [text("summary", child, "summary_a", "Review is continuing")] },
    { info: user("resume_u", child, now + 7), parts: [text("resume", child, "resume_u", "Continue", true)] },
    { info: assistant("active_a", child, "resume_u", now + 8), parts: [tool("after_compaction", "active_a"), text("live_output", child, "active_a", "Checking the final changes")] },
  ]
  await mockOpenCodeServer(page, {
    directory,
    project: { id: "proj_wake", worktree: directory, name: "Wake regression", vcs: "git", time: { created: 1, updated: 1 }, sandboxes: [] },
    provider: { all: [{ id: "opencode", name: "OpenCode", models: { test: { id: "test", name: "Test", limit: { context: 200000 } } } }], connected: ["opencode"], default: { providerID: "opencode", modelID: "test" } },
    sessions: [{ id: parent, projectID: "proj_wake", directory, title: "Coordinate review", version: "dev", time: { created: now, updated: now } }, { id: child, parentID: parent, projectID: "proj_wake", directory, title: "Review changes", version: "dev", time: { created: now, updated: now } }],
    sessionStatus: { [parent]: { type: "busy" }, [child]: { type: "busy" } },
    pageMessages: sessionID => ({ items: sessionID === child ? children : [
      { info: user("parent_u", parent, now - 2), parts: [text("parent_input", parent, "parent_u", "Review my work")] },
      { info: assistant("parent_a", parent, "parent_u", now - 1), parts: [task] },
    ] }),
  })
  await page.addInitScript(({ origin, directory, parent, dirBase64 }) => {
    localStorage.setItem("settings.v3", JSON.stringify({ general: { newLayoutDesigns: true, mossDesign: true, showReasoningSummaries: true, followup: "queue" } }))
    localStorage.setItem("opencode.window.browser.dat:tabs", JSON.stringify([{ type: "session", server: origin, dirBase64, sessionId: parent }]))
    localStorage.setItem("opencode.global.dat:server", JSON.stringify({ projects: { local: [{ worktree: directory, expanded: true }] }, lastProject: { local: directory } }))
  }, { origin, directory, parent, dirBase64: base64Encode(directory) })
  const transport = await installSseTransport<{ directory: string; payload: { type: string; properties: Record<string, unknown> } }>(page, { server: origin })
  await page.clock.setFixedTime(now + 10000)
  await page.goto(`/server/${base64Encode(origin)}/session/${parent}`)
  await expect(page.locator("#ses .hd h1")).toHaveText("Coordinate review")
  await transport.waitForConnection()
  const event = (type: string, properties: Record<string, unknown>) => transport.send({ directory, payload: { type, properties } })
  await event("session.status", { sessionID: parent, status: { type: "busy" } })
  await event("session.status", { sessionID: child, status: { type: "busy" } })
  const card = page.locator('[data-part-id="task_part"]')
  await expect(card.locator(".state-tag")).toHaveText("Running")
  await expect(card).not.toHaveAttribute("open", "")
  await card.locator("summary.agent-head").click()
  await expect(card).toContainText("2 tool calls")
  await expect(card.getByLabel("Subagent elapsed time", { exact: true })).toHaveAttribute("data-running", "true")
  await event("message.updated", { info: user("steer_u", parent, now + 10001) })
  await event("message.part.updated", { part: text("steer_input", parent, "steer_u", "What is the status?") })
  await event("session.status", { sessionID: parent, status: { type: "idle" } })
  await expect(card.locator(".state-tag")).toHaveText("Running")
  await expect(card).toContainText("2 tool calls")
  await page.clock.setFixedTime(now + 20000)
  await expect(card.getByLabel("Subagent elapsed time", { exact: true })).toHaveText("00:20")
  await event("message.part.delta", { sessionID: child, messageID: "active_a", partID: "live_output", field: "text", delta: " after steering" })
  await expect(card).toContainText("Checking the final changes after steering")
  await event("message.part.delta", { sessionID: child, messageID: "active_a", partID: "live_output", field: "text", delta: "\n\nReviewing another observed change with real tool activity.".repeat(80) })
  const buffer = card.getByRole("region", { name:"Subagent live output" })
  await expect(buffer).toContainText("Reviewing another observed change")
  await expect.poll(() => buffer.evaluate(el => el.scrollHeight > el.clientHeight)).toBe(true)
  await expect.poll(() => buffer.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop)).toBeLessThan(2)
  await page.screenshot({ path: info.outputPath("child-live-after-parent-message.png") })
  await event("session.status", { sessionID: child, status: { type: "idle" } })
  await event("message.part.updated", { part: { ...task, state: { ...task.state, status: "completed", metadata: { sessionId: child, background: false }, title: "Review changes", output: "Review complete", time: { start: now, end: now + 21000 } } } })
  await expect(card.locator(".state-tag")).toHaveText("Completed")
  await expect(card.getByLabel("Subagent elapsed time", { exact: true })).toHaveAttribute("data-running", "false")
})
