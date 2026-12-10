import { expect, test } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../utils/mock-server"

const directory = "C:/OpenCode/MossComposer"
const sessionID = "ses_moss_composer_controls"

test("Moss restores controls after agents load and preserves role selections", async ({ page }, testInfo) => {
  await mockOpenCodeServer(page, {
    directory,
    project: { id: "proj_moss", worktree: directory, name: "Moss", vcs: "git", time: { created: 1, updated: 1 }, sandboxes: [] },
    provider: {
      all: [{ id: "opencode", name: "OpenCode", models: {
        "thinking-model": { id: "thinking-model", name: "Thinking Model", limit: { context: 200000 }, variants: { high: {} } },
        "review-model": { id: "review-model", name: "Review Model", limit: { context: 200000 } },
      } }],
      connected: ["opencode"], default: { providerID: "opencode", modelID: "thinking-model" },
    },
    sessions: [{ id: sessionID, projectID: "proj_moss", directory, title: "Moss controls", version: "dev", time: { created: 1, updated: 1 } }],
    pageMessages: () => ({ items: [] }),
  })
  await page.route("**/pty/shells*", (route) => route.fulfill({ json: [], headers: { "access-control-allow-origin": "*" } }))
  const agents = Promise.withResolvers<void>()
  await page.route((url) => url.pathname === "/agent", async (route) => {
    await agents.promise
    await route.fulfill({ json: [{ name: "build", mode: "primary" }, { name: "plan", mode: "primary" }], headers: { "access-control-allow-origin": "*" } })
  })
  await page.addInitScript(() => localStorage.setItem("settings.v3", JSON.stringify({ general: {
    newLayoutDesigns: true, mossDesign: true, showCustomAgents: true, agentVisibilityInitialized: true,
  } })))
  await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
  const composer = page.locator(".sess-comp")
  await expect(composer.locator('[contenteditable="true"]')).toBeVisible().finally(() => agents.resolve())
  const agent = composer.getByRole("button", { name: "Choose agent", exact: true })
  await expect(agent).toHaveText("build")
  await agent.click()
  await page.getByRole("menuitemradio", { name: "plan", exact: true }).click()
  await expect(agent).toHaveText("plan")
  await expect(composer.getByRole("group", { name: "Cycle thinking effort" })).toBeVisible()
  const subagent = composer.locator('[data-action="prompt-subagent-model"]')
  await expect(subagent).toBeVisible()
  await expect(subagent).toHaveCSS("font-size", "12px")
  await subagent.click()
  const picker = page.locator('[data-component="subagent-model-popover"]')
  await picker.locator('[data-role="reviewer"]').click()
  await expect(picker.locator('[data-role="reviewer"]')).toHaveAttribute("aria-pressed", "true")
  expect(await picker.locator('[data-role="reviewer"]').evaluate((button) => {
    const summary = button.querySelector("span + span")!
    return summary.getBoundingClientRect().bottom <= button.getBoundingClientRect().bottom - 4
  })).toBe(true)
  await picker.getByPlaceholder("Search subagent models").fill("Review Model")
  await picker.getByRole("button", { name: "Review Model", exact: true }).click()
  await expect(picker.locator('[data-role="reviewer"]')).toContainText("Review Model")
  await picker.locator('[data-role="researcher"]').click()
  await expect(picker.locator('[data-slot="list-item"][data-selected="true"]')).toContainText("Inherit primary")
  await page.keyboard.press("Escape")
  await expect(picker).toBeHidden()
  await expect(subagent).toContainText("1 role")
  await page.reload()
  await expect(subagent).toContainText("1 role")
  await expect(agent).toHaveText("plan")
  await expect(composer.locator('[contenteditable="true"]')).toBeVisible()
  await expect(composer.locator('[contenteditable="true"]')).toHaveCSS("min-height", "64px")
  const bounds = await composer.boundingBox()
  expect(bounds).not.toBeNull()
  expect(page.viewportSize()!.height - bounds!.y - bounds!.height).toBeLessThan(64)
  await subagent.click()
  await picker.locator('[data-role="reviewer"]').click()
  await expect(picker.locator('[data-slot="list-item"][data-selected="true"]')).toHaveText("Review Model")
  for (const colorScheme of ["light", "dark"] as const) {
    await page.emulateMedia({ colorScheme })
    await expect(page.locator("html")).toHaveAttribute("data-color-scheme", colorScheme)
    await page.screenshot({ path: testInfo.outputPath(`picker-${colorScheme}.png`) })
  }
})
