import { expect, test, type Page } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { mockOpenCodeServer } from "../performance/utils/mock-server"
import { installSseTransport } from "../utils/sse-transport"

const directory = "/moss/flow", sessionID = "ses_flow", origin = "http://127.0.0.1:3011"
const user = { id: "u", sessionID, role: "user", agent: "build", model: { providerID: "opencode", modelID: "test" }, time: { created: 1 } }
const answer = { id: "a", sessionID, role: "assistant", agent: "build", mode: "build", parentID: "u", modelID: "test", providerID: "opencode", path: { cwd: directory, root: directory }, cost: 0, tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } }, time: { created: 2 } }
const text = (id: string, value: string) => ({ id, messageID: "a", sessionID, type: "text", text: value })
const tool = (id: string, name: string) => ({ id, messageID: "a", sessionID, type: "tool", tool: name, callID: id, state: { status: "completed", input: { description: "Inspect implementation" }, metadata: {}, output: "Detailed output remains available", title: name, time: { start: 3, end: 4 } } })
async function setup(page: Page, parts: unknown[], completed = false, files: { fileList?: (path:string) => unknown; fileContent?: (path:string) => unknown | Promise<unknown>; vcsDiff?: unknown[] } = {}) {
  await mockOpenCodeServer(page, {
    directory,
    project: { id: "proj_flow", worktree: directory, name: "Flow", vcs: "git", time: { created: 1, updated: 1 }, sandboxes: [] },
    provider: { all: [{ id: "opencode", name: "OpenCode", models: { test: { id: "test", name: "Test", limit: { context: 200000 } } } }], connected: ["opencode"], default: { providerID: "opencode", modelID: "test" } },
    sessions: [{ id: sessionID, projectID: "proj_flow", directory, title: "A calmer conversation", version: "dev", time: { created: 1, updated: 1 } }],
    pageMessages: () => ({ items: [{ info: user, parts: [{ id: "user_part", sessionID, messageID: "u", type: "text", text: "Review the changes and verify that the implementation is ready. Keep the original context and explain the result clearly." }] }, { info: completed ? { ...answer, finish: "stop", time: { created: 2, completed: 8 } } : answer, parts }] }),
    ...files,
  })
  await page.addInitScript(({ directory, sessionID, origin, dirBase64 }) => {
    localStorage.setItem("settings.v3", JSON.stringify({ general: { newLayoutDesigns: true, mossDesign: true, showReasoningSummaries: true } }))
    localStorage.setItem("opencode.window.browser.dat:tabs", JSON.stringify([{ type: "session", server: origin, dirBase64, sessionId: sessionID }]))
    localStorage.setItem("opencode.global.dat:server", JSON.stringify({ projects: { local: [{ worktree: directory, expanded: true }] }, lastProject: { local: directory } }))
  }, { directory, sessionID, origin, dirBase64: base64Encode(directory) })
  const stream = await installSseTransport<{ directory: string; payload: { type: string; properties: Record<string, unknown> } }>(page, { server: origin })
  await page.goto(`/server/${base64Encode(origin)}/session/${sessionID}`)
  await expect(page.locator("#ses .hd h1")).toHaveText("A calmer conversation")
  await expect(page.locator('.user[data-message-id="u"]')).toContainText("Review the changes")
  await stream.waitForConnection()
  return (type: string, properties: Record<string, unknown>) => stream.send({ directory, payload: { type, properties } })
}

test("thinking remains open while tool groups stay collapsed without remounting", async ({ page }, info) => {
  const reasoning = { ...text("p1", "I will inspect the implementation, then run the affected checks."), type: "reasoning", time: { start: 2 } }
  const event = await setup(page, [reasoning, tool("p2", "read")])
  await event("session.status", { sessionID, status: { type: "busy" } })
  const thinking = page.locator('[data-part-id="p1"]')
  const group = page.locator('[data-context-group="p2"]')
  await expect(thinking).toHaveAttribute("open", "")
  await expect(group).not.toHaveAttribute("open", "")
  await expect(group).toContainText("1 tool call")
  await group.evaluate(element => element.setAttribute("data-stable-test", "same-node"))
  await event("message.part.updated", { part: tool("p3", "bash") })
  await expect(group).toContainText("2 tool calls")
  await expect(group).toHaveAttribute("data-stable-test", "same-node")
  await expect(group).not.toHaveAttribute("open", "")
  await event("message.part.updated", { part: { ...text("p4", "The implementation is sound. I will review the final diff."), type: "reasoning", time: { start: 5, end: 6 } } })
  await event("message.part.updated", { part: tool("p5", "write") })
  await event("message.part.updated", { part: text("p6", "The change is implemented and the affected checks passed.") })
  await event("message.updated", { info: { ...answer, finish: "stop", time: { created: 2, completed: 8 } } })
  await event("session.status", { sessionID, status: { type: "idle" } })
  await expect(thinking).toHaveAttribute("open", "")
  await expect(page.locator(".activity-group")).toHaveCount(2)
  await expect(page.locator('[data-context-group="p5"]')).toContainText("1 tool call")
  await group.locator("summary.group-heading").click()
  await expect(group).toHaveAttribute("open", "")
  const nested = group.locator('[data-part-id="p2"]')
  await expect(nested).not.toHaveAttribute("open", "")
  await nested.locator("summary.tool-head").click()
  await expect(nested).toContainText("Detailed output remains available")
  await group.locator("summary.group-heading").click()
  for (const width of [1440, 390]) for (const theme of ["light", "dark"] as const) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 1000 })
    await page.emulateMedia({ colorScheme: theme })
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
    await page.screenshot({ path: info.outputPath(`flow-${width}-${theme}.png`) })
  }
})

test("live thinking scrolls inside its frame, pauses for reading and keeps its header visible", async ({ page }, info) => {
  const paragraph = "A real streamed reasoning paragraph with enough text to wrap across the available reading width.\n\n"
  const event = await setup(page, [{ ...text("reasoning", paragraph.repeat(45)), type:"reasoning", time:{start:2} }])
  await event("session.status", { sessionID, status:{type:"busy"} })
  const region = page.getByRole("region", {name:"Thinking output"})
  const card = page.locator('[data-part-id="reasoning"]')
  const gap = () => region.evaluate(el => el.scrollHeight - el.clientHeight - el.scrollTop)
  await expect.poll(gap).toBeLessThan(2)
  const header = await card.locator("summary").boundingBox()
  const feed = await page.locator("#ses .tl").boundingBox()
  expect(header!.y).toBeGreaterThanOrEqual(feed!.y)
  await event("message.part.delta", {sessionID,messageID:"a",partID:"reasoning",field:"text",delta:paragraph.repeat(8)})
  await expect.poll(gap).toBeLessThan(2)
  expect(Math.abs((await card.locator("summary").boundingBox())!.y - header!.y)).toBeLessThan(3)
  await region.dispatchEvent("wheel", {deltaY:-200})
  await region.evaluate(el => {el.scrollTop=0})
  await event("message.part.delta", {sessionID,messageID:"a",partID:"reasoning",field:"text",delta:paragraph.repeat(4)})
  await expect(page.getByRole("button",{name:"Follow live output"})).toBeVisible()
  await expect(page.locator(".jump-latest")).toHaveCount(0)
  await expect.poll(() => region.evaluate(el => el.scrollTop)).toBeLessThan(3)
  await page.getByRole("button",{name:"Follow live output"}).click()
  await expect.poll(gap).toBeLessThan(2)
  for (const width of [1440,390]) {
    await page.setViewportSize({width,height:width===390?844:1000})
    await expect.poll(gap).toBeLessThan(2)
    expect((await card.locator("summary").boundingBox())!.y).toBeGreaterThanOrEqual((await page.locator("#ses .tl").boundingBox())!.y)
    await page.screenshot({path:info.outputPath(`buffer-${width}.png`)})
  }
  await page.emulateMedia({reducedMotion:"reduce"})
  await event("message.part.delta", {sessionID,messageID:"a",partID:"reasoning",field:"text",delta:paragraph.repeat(3)})
  await expect.poll(gap).toBeLessThan(2)
  expect(await region.locator("..").evaluate(el => getComputedStyle(el,"::before").transitionDuration)).toBe("0s")
})

test("file inspector fetches only the selection, supports actual diff and ignores a delayed previous file", async ({page}, info) => {
  const reads:string[]=[]
  const delayed=Promise.withResolvers<unknown>()
  const patch="diff --git a/src/client.ts b/src/client.ts\n--- a/src/client.ts\n+++ b/src/client.ts\n@@ -1 +1 @@\n-export const live = false\n+export const live = true\n"
  await setup(page,[text("p1","Done")],true,{
    vcsDiff:[{file:"src/client.ts",additions:1,deletions:1,patch}],
    fileList:()=>[{name:"client.ts",path:"src/client.ts",type:"file",ignored:false},{name:"other.ts",path:"src/other.ts",type:"file",ignored:false},{name:"slow.ts",path:"src/slow.ts",type:"file",ignored:false}],
    fileContent:path=>{reads.push(path);return path.endsWith("slow.ts")?delayed.promise:{type:"text",content:path.endsWith("client.ts")?"export const live = true":"export const other = 42"}},
  })
  const side=page.locator("aside.side")
  await side.getByRole("button",{name:"Files",exact:true}).click()
  expect(reads).toEqual([])
  await side.getByRole("button",{name:/^client.ts/}).click()
  const reader=page.getByRole("dialog")
  await expect(reader).toContainText("File inspector")
  expect((await reader.boundingBox())!.x).toBeGreaterThanOrEqual(0)
  expect((await reader.boundingBox())!.x + (await reader.boundingBox())!.width).toBeLessThanOrEqual(page.viewportSize()!.width)
  await expect(reader.locator(".moss-reader-code")).toContainText("export const live = true")
  expect(reads).toEqual(["src/client.ts"])
  await reader.getByRole("button",{name:"Changes",exact:true}).click()
  await expect(reader.locator('[data-reader-mode="diff"]')).toContainText("export const live = false")
  await expect(reader.locator('[data-reader-mode="diff"]')).toContainText("export const live = true")
  await page.screenshot({path:info.outputPath("file-inspector-diff.png")})
  await reader.getByRole("button", {name:"Unified",exact:true}).click()
  await expect(reader.getByRole("button", {name:"Side by side",exact:true})).toHaveAttribute("aria-pressed","true")
  await page.emulateMedia({colorScheme:"dark"})
  await expect(reader.locator('[data-reader-mode="diff"]')).toContainText("export const live = false")
  await expect(reader.locator('[data-reader-mode="diff"]')).toContainText("export const live = true")
  await page.screenshot({path:info.outputPath("file-inspector-split-dark.png")})
  await reader.getByRole("button",{name:/^slow.ts/}).click()
  await expect.poll(()=>reads.includes("src/slow.ts")).toBe(true)
  await reader.getByRole("button",{name:/^other.ts/}).click()
  await expect(reader.locator(".moss-reader-code")).toContainText("export const other = 42")
  delayed.resolve({type:"text",content:"OBSOLETE CONTENT"})
  await expect(reader.locator(".moss-reader-code")).not.toContainText("OBSOLETE CONTENT")
  await page.setViewportSize({width:390,height:844})
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
  await page.screenshot({path:info.outputPath("file-inspector-390.png")})
  await page.keyboard.press("Escape")
  await expect(reader).toHaveCount(0)
})

test("model suggestions submit a normal continuation once and disappear", async ({ page }, info) => {
  const result = { ...text("p1", "The change is implemented and all affected checks passed."), metadata: { "moss.nextActions": { messageID: "a", userID: "u", items: [{ title: "Review the implementation", prompt: "Review the implementation and report any remaining issues." }, { title: "Prepare the next change", prompt: "Suggest the next scoped improvement." }] } } }
  await setup(page, [result], true)
  const requests: unknown[] = []
  await page.route(url => url.pathname.endsWith("/prompt_async") || /^\/api\/session\/[^/]+\/prompt$/.test(url.pathname), async route => { requests.push(route.request().postDataJSON()); await route.fulfill({ status: 204 }) })
  const suggestions = page.getByRole("navigation", { name: "Suggested next actions" })
  await expect(suggestions.getByRole("button")).toHaveCount(2)
  await page.screenshot({ path: info.outputPath("suggestions.png") })
  await suggestions.getByRole("button", { name: "Review the implementation", exact: true }).click()
  await expect.poll(() => requests.length).toBe(1)
  expect(JSON.stringify(requests[0])).toContain("Review the implementation and report any remaining issues.")
  await expect(suggestions).toHaveCount(0)
  await expect(page.locator('.sess-comp [contenteditable="true"]')).toHaveText("")
})
