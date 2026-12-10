import { expect, test } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../utils/mock-server"

const directory = "C:/OpenCode/MossEnhance"
const sessionID = "ses_moss_enhance_toggle"

test("Enhance chip communicates and persists its active state", async ({ page }) => {
  await mockOpenCodeServer(page, {
    directory,
    project: { id: "proj_moss_enhance", worktree: directory, name: "Moss Enhance", vcs: "git", time: { created: 1, updated: 1 }, sandboxes: [] },
    provider: {
      all: [{ id: "opencode", name: "OpenCode", models: { "enhance-model": { id: "enhance-model", name: "Enhance Model", limit: { context: 200000 } } } }],
      connected: ["opencode"], default: { providerID: "opencode", modelID: "enhance-model" },
    },
    sessions: [{ id: sessionID, projectID: "proj_moss_enhance", directory, title: "Enhance toggle", version: "dev", time: { created: 1, updated: 1 } }],
    pageMessages: () => ({ items: [] }),
  })
  await page.route("**/pty/shells*", (route) => route.fulfill({ json: [], headers: { "access-control-allow-origin": "*" } }))
  await page.addInitScript(() => localStorage.setItem("settings.v3", JSON.stringify({ general: { newLayoutDesigns: true, mossDesign: true } })))
  await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
  const composer = page.locator(".sess-comp")
  await expect(composer.locator('[contenteditable="true"]')).toBeVisible()
  const toggle = composer.locator(".moss-enhance-toggle")
  await expect(toggle).toBeVisible()
  await expect(toggle).toHaveAttribute("aria-pressed", "false")
  await page.screenshot({ path: process.env.MOSS_TOGGLE_SHOTS + "-off.png", clip: { x: 0, y: 0, width: 720, height: 420 } })
  await toggle.click()
  await expect(toggle).toHaveAttribute("aria-pressed", "true")
  await page.screenshot({ path: process.env.MOSS_TOGGLE_SHOTS + "-on.png", clip: { x: 0, y: 0, width: 720, height: 420 } })
  await page.reload()
  await expect(toggle).toHaveAttribute("aria-pressed", "true")
  await toggle.click()
  await expect(toggle).toHaveAttribute("aria-pressed", "false")
})
