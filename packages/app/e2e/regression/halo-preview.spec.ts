import { expect, test } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../utils/mock-server"

const directory = "/halo/preview"
const sessionID = "ses_halo_reference"
const projectID = "proj_halo_reference"
const stamp = Date.now() - 30000
const text = (messageID: string, id: string, value: string) => ({ id, messageID, sessionID, type: "text", text: value })
const rows = [
  { info: { id: "msg_01", sessionID, role: "user", time: { created: stamp }, agent: "build", model: { providerID: "opencode", modelID: "test" } },
    parts: [text("msg_01", "prt_01", "Put together Thursday’s investor update from November’s numbers. Match the tone of the March one.")] },
  { info: { id: "msg_02", sessionID, role: "assistant", parentID: "msg_01", time: { created: stamp + 100, completed: stamp + 18400 }, agent: "build", mode: "build", modelID: "test", providerID: "opencode", path: { cwd: directory, root: directory }, cost: 0, tokens: { input: 37000, output: 1200, reasoning: 0, cache: { read: 0, write: 0 } } },
    parts: [
      text("msg_02", "prt_02", "On it. I’ll reconcile the books first, then draft against the March update so the tone carries over."),
      ...["Pulled November exports from Stripe and Mercury", "Reconciled 214 transactions, 2 flagged", "Drafted the narrative in the tone of the March update", "Checked runway against the Q4 plan", "Laid out six slides"].map((title, i) => ({ id: `prt_0${3 + i}`, messageID: "msg_02", sessionID, type: "tool", tool: ["finance.fetch", "sheets.reconcile", "docs.write", "python.run", "keynote.build"][i], callID: `call_${i}`, state: { status: "completed", input: { description: title }, output: "Verified output", title, metadata: {}, time: { start: stamp + i * 1200, end: stamp + (i + 1) * 1200 } } })),
    ] },
]

test("Halo workspace layout and navigation", async ({ page }) => {
  const errors: string[] = []
  page.on("pageerror", (error) => errors.push(error.message))
  await mockOpenCodeServer(page, {
    directory,
    project: { id: projectID, worktree: directory, name: "My workspace", vcs: "git", time: { created: stamp, updated: stamp }, sandboxes: [] },
    provider: { all: [{ id: "opencode", name: "OpenCode", models: { test: { id: "test", name: "Test", limit: { context: 200000 } } } }], connected: ["opencode"], default: { providerID: "opencode", modelID: "test" } },
    sessions: [
      { id: sessionID, projectID, directory, title: "Thursday’s investor update", version: "dev", time: { created: stamp, updated: stamp + 19000 } },
      ...["Ledger", "Scribe", "Courier", "Scout"].map((title, i) => ({ id: `ses_halo_child_${i}`, parentID: sessionID, projectID, directory, title, version: "dev", time: { created: stamp, updated: stamp + 1000 } })),
      ...["Q4 board prep", "Hiring pipeline sync", "Contract redlines, Northwind"].map((title, i) => ({ id: `ses_halo_recent_${i}`, projectID, directory, title, version: "dev", time: { created: stamp, updated: stamp + 10000 - i } })),
    ],
    pageMessages: (id) => ({ items: id === sessionID ? rows : [] }),
  })
  await page.route("**/pty/shells*", (route) => route.fulfill({ json: [] }))
  await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
  await expect(page.getByRole("heading", { name: "Thursday’s investor update" })).toBeVisible()
  await expect(page.locator(".halo-step-dot")).toHaveCount(5)
  await expect(page.locator("[data-slot=prompt-entry]")).toBeVisible()
  const geometry = () => page.evaluate(() => {
    const r = document.querySelector(".halo-window")!.getBoundingClientRect()
    const title = document.querySelector(".halo-window-title")!.getBoundingClientRect()
    return { x: (r.left + r.right) / 2 - innerWidth / 2, y: (r.top + r.bottom) / 2 - innerHeight / 2,
      title: (title.left + title.right - r.left - r.right) / 2, viewport: innerWidth, doc: document.documentElement.scrollWidth }
  })
  await expect.poll(async () => {
    const { x, y, title } = await geometry()
    return Math.max(Math.abs(x), Math.abs(y), Math.abs(title))
  }).toBeLessThan(1)
  const desktop = await geometry()
  expect(desktop.doc).toBe(desktop.viewport)
  await page.screenshot({ path: "/tmp/opencode-halo-dark.png", animations: "disabled" })
  await page.getByRole("button", { name: "Toggle theme" }).click()
  await expect(page.locator("html")).toHaveAttribute("data-color-scheme", "light")
  await page.screenshot({ path: "/tmp/opencode-halo-light.png", animations: "disabled" })
  await page.getByRole("button", { name: "Toggle theme" }).click()
  await page.locator("header .halo-bar-actions button").first().click()
  await expect(page.locator(".palette")).toBeVisible()
  await page.keyboard.press("Escape")
  await expect(page.locator(".palette")).toHaveCount(0)
  await page.locator(".halo-nav").getByRole("button", { name: "Runs" }).click()
  await expect(page.getByRole("heading", { name: "Runs", exact: true })).toBeVisible()
  await expect(page.locator(".halo-runs").getByRole("link", { name: /Thursday’s/ })).toBeVisible()
  await page.screenshot({ path: "/tmp/opencode-halo-runs.png", animations: "disabled" })
  await page.locator(".halo-nav").getByRole("button", { name: "Today" }).click()
  await page.locator("summary.tool-head").first().click()
  await expect(page.locator(".tool[open]")).toContainText("Verified output")
  await page.locator("summary.tool-head").first().click()
  await page.setViewportSize({ width: 608, height: 768 })
  const compact = await geometry()
  expect(Math.abs(compact.x)).toBeLessThan(1)
  expect(compact.doc).toBe(compact.viewport)
  await expect(page.locator(".halo-rail")).toBeHidden()
  await page.getByRole("button", { name: "Sections" }).click()
  await expect(page.locator(".halo-rail")).toBeVisible()
  await page.getByRole("button", { name: "Inspector" }).click()
  await expect(page.locator(".halo-inspector")).toBeVisible()
  await page.getByRole("button", { name: "Inspector" }).click()
  await page.screenshot({ path: "/tmp/opencode-halo-compact.png", animations: "disabled" })
  expect(errors).toEqual([])
})
