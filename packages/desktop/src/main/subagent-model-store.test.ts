import { afterEach, expect, test } from "bun:test"
import { mkdtemp, readFile, rm } from "node:fs/promises"
import { tmpdir } from "node:os"
import { join } from "node:path"
import {
  subagentModelFile,
  saveSubagentModelFile,
  clearSubagentModelFile,
  SUBAGENT_ROLES,
} from "./subagent-model-store"

const roots: string[] = []
async function store() {
  const root = await mkdtemp(join(tmpdir(), "consultant-model-store-"))
  roots.push(root)
  return join(root, "subagent-model.json")
}
const pin = (modelID: string) => ({ providerID: "test", modelID })
afterEach(async () => {
  await Promise.all(roots.splice(0).map((root) => rm(root, { recursive: true, force: true })))
})

test("concurrent IPC saves preserve Consultant, All, and every other role", async () => {
  const file = await store()
  const results = await Promise.all([
    saveSubagentModelFile(file, pin("main")),
    ...SUBAGENT_ROLES.map((role) => saveSubagentModelFile(file, pin(role), undefined, role)),
    ...SUBAGENT_ROLES.map((role) => saveSubagentModelFile(file, pin("chat-" + role), "chat", role)),
  ])
  expect(results.every((result) => result.ok)).toBe(true)
  const data = JSON.parse(await readFile(file, "utf8"))
  expect(data.default.global).toEqual(pin("main"))
  for (const role of SUBAGENT_ROLES) {
    expect(data.default.roles[role]).toEqual(pin(role))
    expect(data.sessions.chat.roles[role]).toEqual(pin("chat-" + role))
  }
})

test("clear and save share ordering; failed saves do not poison the queue", async () => {
  const file = await store()
  await saveSubagentModelFile(file, pin("old"), "chat", "consultant")
  const results = await Promise.all([
    clearSubagentModelFile(file, "chat", "consultant"),
    saveSubagentModelFile(file, { modelID: "invalid" }, "chat", "consultant"),
    saveSubagentModelFile(file, pin("new"), "chat", "consultant"),
    saveSubagentModelFile(file, pin("all"), "chat"),
  ])
  expect(results.map((result) => result.ok)).toEqual([true, false, true, true])
  const data = JSON.parse(await readFile(file, "utf8"))
  expect(data.sessions.chat.roles.consultant).toEqual(pin("new"))
  expect(data.sessions.chat.global).toEqual(pin("all"))
})

test("desktop model file follows the same explicit path and XDG state home as the backend", () => {
  expect(subagentModelFile("/desktop", {})).toBe("/desktop/opencode/subagent-model.json")
  expect(subagentModelFile("/desktop", { XDG_STATE_HOME: "/custom-state" })).toBe(
    "/custom-state/opencode/subagent-model.json",
  )
  expect(
    subagentModelFile("/desktop", { XDG_STATE_HOME: "/custom-state", AETHYROS_ENGINE_SUBAGENT_MODEL_FILE: " /custom.json " }),
  ).toBe("/custom.json")
})
