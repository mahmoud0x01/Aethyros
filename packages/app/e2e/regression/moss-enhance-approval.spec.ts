import { expect, test, type Page } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../utils/mock-server"

const directory = "C:/OpenCode/MossEnhance"
const sessionID = "ses_moss_enhance_toggle"

async function setup(page: Page) {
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

}

test("enhancement requires approval, sends the edited prompt once and retains a scoped candidate", async ({ page }) => {
  await setup(page)
  const sent: unknown[] = [], rewrites: unknown[] = []
  await page.route("**/*", async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() !== "POST" || !path.includes(`/session/${sessionID}/`)) return route.fallback()
    const body = req.postDataJSON()
    if (path.endsWith("/enhance")) {
      rewrites.push(body)
      return route.fulfill({ json: { text: body.feedback ? "Prefer concise requests." : "Inspect the bug and explain the cause." } })
    }
    sent.push(body)
    return route.fulfill({ status: 204 })
  })
  await page.locator(".moss-enhance-toggle").click()
  const editor = page.locator('.sess-comp [contenteditable="true"]')
  await editor.fill("please check bug")
  await page.locator('[data-action="prompt-submit"]').click()
  const preview = page.getByRole("textbox", { name: "Enhanced prompt", exact: true })
  await expect(preview).toHaveValue("Inspect the bug and explain the cause.")
  expect(rewrites).toHaveLength(1)
  expect(sent).toHaveLength(0)
  await preview.fill("Inspect the bug. Keep the explanation concise.")
  await page.getByRole("button", { name: "Approve & send", exact: true }).click()
  await expect.poll(() => sent.length).toBe(1)
  expect(JSON.stringify(sent[0])).toContain("Inspect the bug. Keep the explanation concise.")
  await page.getByRole("button", { name: "Preference candidates", exact: true }).click()
  await expect(page.getByRole("textbox", { name: "Candidate preference" })).toHaveValue("Prefer concise requests.")
  await expect(page.getByRole("combobox", { name: "Candidate scope" })).toHaveValue("session")
  await expect(page.getByText("Local review notes only.", { exact: false })).toBeVisible()
})

test("failed enhancement preserves the original and never submits without approval", async ({ page }) => {
  await setup(page)
  let sent = 0
  await page.route("**/*", async route => {
    const req = route.request(), path = new URL(req.url()).pathname
    if (req.method() !== "POST" || !path.includes(`/session/${sessionID}/`)) return route.fallback()
    if (path.endsWith("/enhance")) return route.fulfill({ status: 429, json: { error: { type: "FreeUsageLimitError", message: "Free usage limit reached" } } })
    sent++
    return route.fulfill({ status: 204 })
  })
  await page.locator(".moss-enhance-toggle").click()
  const editor = page.locator('.sess-comp [contenteditable="true"]')
  await editor.fill("my unchanged original")
  await page.locator('[data-action="prompt-submit"]').click()
  await expect(page.locator('.moss-enhancement [role="alert"]')).toBeVisible()
  expect(sent).toBe(0)
  await page.locator(".moss-enhancement footer").getByRole("button", { name: "Cancel", exact: true }).click()
  await expect(editor).toHaveText("my unchanged original")
  expect(sent).toBe(0)
})
