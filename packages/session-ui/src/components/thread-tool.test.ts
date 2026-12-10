import { expect, test } from "bun:test"
import type { ToolPart } from "@opencode-ai/sdk/v2"
import { threadTool, workDuration } from "./thread-tool"

const part = (tool: string, metadata = {}, output = "done") =>
  ({
    id: "p_public",
    sessionID: "ses_public",
    messageID: "msg_public",
    type: "tool",
    callID: "call_public",
    tool,
    state: {
      status: "completed",
      title: "Public QA",
      input: { filePath: "src/auth.ts" },
      metadata,
      output,
      time: { start: 100, end: 18100 },
    },
  }) as ToolPart

test("uses actual unified edit hunks while excluding headers and context", () => {
  const result = threadTool(
    part("edit", { diff: "--- a/auth.ts\n+++ b/auth.ts\n@@ -1 +1 @@\n-before\n+after\n unchanged" }),
  )
  expect(result.kind).toBe("edit")
  expect(result.target).toBe("src/auth.ts")
  expect(result.diff).toEqual(["-before", "+after"])
  expect(result.done).toBe(true)
})

test("recognizes connected filesystem tools and bounds large outputs", () => {
  expect(threadTool(part("filesystem_read_text_file", {}, "\x1b[31mactual text\x1b[0m")).result).toBe("actual text")
  const result = threadTool(
    part("filesystem_edit_file", {}, Array.from({ length: 100 }, (_, i) => `+line ${i}`).join("\n")),
  )
  expect(result.diff).toHaveLength(12)
  expect(threadTool(part("bash", {}, "x".repeat(10000))).result).toHaveLength(160)
})

test("retains special card renderers and distinguishes a launched background task from success", () => {
  expect(threadTool(part("task", { background: true })).special).toBe(true)
  expect(threadTool(part("task", { background: true })).done).toBe(false)
  expect(threadTool(part("consultant_disposition")).special).toBe(true)
})

test("measures the actual work interval and handles an empty turn", () => {
  expect(workDuration([])).toBeUndefined()
  expect(workDuration([part("read"), part("bash")])).toBe(18000)
})
