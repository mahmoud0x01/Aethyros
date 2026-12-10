import { expect, test, type Page } from "@playwright/test"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { writeFileSync } from "node:fs"
import { mockOpenCodeServer } from "../utils/mock-server"
import { installSseTransport } from "../utils/sse-transport"

const directory = "/moss/chat-regression"
const sessionID = "ses_moss_chat"
const user = (id: string, created = 1) => ({ id, sessionID, role: "user", time: { created }, agent: "build", model: { providerID: "opencode", modelID: "test" } })
const assistant = (id: string, parentID: string, created = 2) => ({ id, sessionID, role: "assistant", parentID, time: { created }, agent: "build", mode: "build", modelID: "test", providerID: "opencode", path: { cwd: directory, root: directory }, cost: 0, tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } } })
const text = (messageID: string, id: string, value: string) => ({ id, messageID, sessionID, type: "text", text: value })

type Envelope = { directory: string; payload: { type: string; properties: Record<string, unknown> } }
async function setup(page: Page, messages: { info: Record<string, unknown>; parts: Record<string, unknown>[] }[], children: { info: Record<string, unknown>; parts: Record<string, unknown>[] }[] = [], paginate = false) {
  await mockOpenCodeServer(page, {
    directory, project: { id: "proj_moss_chat", worktree: directory, name: "Moss Chat", vcs: "git", time: { created: 1, updated: 1 }, sandboxes: [] },
    provider: { all: [{ id: "opencode", name: "OpenCode", models: { test: { id: "test", name: "Test", limit: { context: 200000 } } } }], connected: ["opencode"], default: { providerID: "opencode", modelID: "test" } },
    sessions: [{ id: sessionID, projectID: "proj_moss_chat", directory, title: "Moss chat", version: "dev", time: { created: 1, updated: 1 } }, { id: "ses_moss_child", parentID: sessionID, projectID: "proj_moss_chat", directory, title: "Inspect files", version: "dev", time: { created: 2, updated: 2 } }],
    pageMessages: (id, limit, before) => {
      const items = id === "ses_moss_child" ? children : messages
      if (!paginate) return {items}
      const end = before ? items.findIndex(row => row.info.id === before) : items.length
      const start = Math.max(0, end - limit)
      return {items: items.slice(start, end), cursor: start > 0 ? String(items[start].info.id) : undefined}
    },
  })
  await page.route("**/pty/shells*", route => route.fulfill({ json: [], headers: { "access-control-allow-origin": "*" } }))
  await page.addInitScript(() => localStorage.setItem("settings.v3", JSON.stringify({ general: { newLayoutDesigns: true, mossDesign: true, showReasoningSummaries: true } })))
  return installSseTransport<Envelope>(page, { server: process.env.PLAYWRIGHT_BASE_URL ?? "http://127.0.0.1:3001" })
}

test("production feed benchmark", async ({ page }) => {
  const messages = Array.from({ length: 60 }, (_, n) => [
    { info: user(`msg_${n.toString().padStart(3, "0")}_user`, n * 2 + 1), parts: [text(`msg_${n.toString().padStart(3, "0")}_user`, `prt_${n}_u`, `Question ${n}`)] },
    { info: { ...assistant(`msg_${n.toString().padStart(3, "0")}_assistant`, `msg_${n.toString().padStart(3, "0")}_user`, n * 2 + 2), time: { created: n * 2 + 2, completed: n * 2 + 3 } }, parts: [text(`msg_${n.toString().padStart(3, "0")}_assistant`, `prt_${n}_a`, `Answer ${n}: a short response with useful details.`)] },
  ]).flat()
  await setup(page, messages)
  const samples: number[] = []
  for (let n = 0; n < 3; n++) {
    const start = performance.now()
    await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
    await expect(page.locator(".tl article")).toHaveCount(120)
    await expect(page.locator(".tl")).toContainText("Answer 59")
    samples.push(performance.now() - start)
  }
  const report = { samples, medianMs: [...samples].sort((a,b) => a-b)[1], messages: 120 }
  if (process.env.MOSS_BENCHMARK_REPORT) writeFileSync(process.env.MOSS_BENCHMARK_REPORT, JSON.stringify(report, null, 2))
  console.log("PRODUCTION_BENCHMARK", report)
})


test("streams reasoning, text, subagent previews and tools in event order without duplicate users", async ({ page }, testInfo) => {
  const reasoning = { ...text("a", "prt_001", "Inspecting files"), type: "reasoning", time: { start: 2 } }
  const before = text("a", "prt_002", "Before spawning")
  const childUser = { ...user("child_u", 3), sessionID: "ses_moss_child" }
  const childAssistant = { ...assistant("child_a", "child_u", 4), sessionID: "ses_moss_child" }
  const childText = { ...text("child_a", "child_p", "Child inspecting the repository"), sessionID: "ses_moss_child" }
  const transport = await setup(page, [
    { info: user("u"), parts: [text("u", "user_p", "continue once")] },
    { info: assistant("a", "u"), parts: [reasoning, before] },
  ], [{ info: childUser, parts: [{...text("child_u", "child_input", "Inspect files"), sessionID: "ses_moss_child"}] }, { info: childAssistant, parts: [childText] }])
  await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
  await expect(page.locator(".tl")).toContainText("Before spawning")
  await transport.waitForConnection()
  const event = (type: string, properties: Record<string, unknown>) => transport.send({ directory, payload: { type, properties } })
  await event("message.updated", { info: user("u") })
  await expect(page.locator('.tl .user[data-message-id="u"]')).toHaveCount(1)
  await event("session.status", { sessionID, status: { type: "busy" } })
  await event("message.part.delta", { sessionID, messageID: "a", partID: reasoning.id, field: "text", delta: " and checking tools" })
  await expect(page.locator('[data-part-type="reasoning"]')).toContainText("Inspecting files and checking tools")
  await event("message.part.delta", { sessionID, messageID: "a", partID: before.id, field: "text", delta: " the reviewer" })
  await expect(page.locator('[data-part-id="prt_002"]')).toContainText("Before spawning the reviewer")
  await page.clock.setFixedTime(1003)
  const task = { id: "prt_003", sessionID, messageID: "a", type: "tool", tool: "task", callID: "task_call", state: { status: "running", input: { description: "Inspect files", prompt: "Inspect files", subagent_type: "reviewer" }, metadata: { sessionId: "ses_moss_child" }, time: { start: 3 } } }
  await event("message.part.updated", { part: task })
  const taskCard = page.locator('[data-part-id="prt_003"]')
  await expect(taskCard).toContainText("Inspect files")
  await expect(taskCard).toContainText("Child inspecting the repository")
  await expect(taskCard.getByLabel("Subagent elapsed time",{exact:true})).toHaveText("00:01")
  await page.clock.setFixedTime(5003)
  await expect(taskCard.getByLabel("Subagent elapsed time",{exact:true})).toHaveText("00:05")
  await event("message.part.delta", { sessionID: "ses_moss_child", messageID: "child_a", partID: "child_p", field: "text", delta: " live" })
  await expect(taskCard).toContainText("Child inspecting the repository live")
  await event("message.part.updated", { part: { ...task, state: { ...task.state, status: "completed", output: "Subagent finished\nVerified the files", title: "Inspect files", time: { start: 3, end: 4 } } } })
  await expect(taskCard).toContainText("Verified the files")
  await expect(taskCard.getByLabel("Subagent elapsed time",{exact:true})).toHaveText("00:00")
  const shell = { id: "prt_004", sessionID, messageID: "a", type: "tool", tool: "bash", callID: "shell_call", state: { status: "completed", input: { command: "printf verified", description: "Verify output" }, metadata: {}, output: "verified\nsecond output line", title: "Verify output", time: { start: 5, end: 6 } } }
  await event("message.part.updated", { part: shell })
  const shellCard = page.locator('[data-part-id="prt_004"]')
  await shellCard.locator('summary.tool-head').click()
  await expect(shellCard).toContainText("second output line")
  await event("message.part.updated", { part: text("a", "prt_005", "Final answer") })
  await expect(page.locator('[data-part-id="prt_005"]')).toContainText("Final answer")
  await expect.poll(() => page.locator('.moss-feed-content > [data-part-id]').evaluateAll(nodes => nodes.map(node => node.getAttribute("data-part-id")))).toEqual(["prt_001", "prt_002", "prt_003", "prt_004", "prt_005"])
  await event("message.updated", { info: { ...assistant("a", "u"), time: { created: 2, completed: 7 } } })
  await event("session.status", { sessionID, status: { type: "idle" } })
  await expect(page.locator('.moss-stream-status')).toBeHidden()
  await expect(page.locator('.tl .user')).toHaveCount(1)
  await page.screenshot({ path: testInfo.outputPath("moss-chat.png") })
})

test('streaming follows the bottom, preserves reading position, and releases live orb canvases', async ({page}) => {
  const rows = Array.from({length:30},(_,n)=>({info:user(`u_${String(n).padStart(3,'0')}`,1700000000000+n),parts:[text(`u_${String(n).padStart(3,'0')}`,`p_${n}`,`Earlier message ${n}\n`+'History detail. '.repeat(30))]}))
  const reasoning={...text('z_answer','z_reasoning','Inspecting the streaming activity'),type:'reasoning',time:{start:1700000000040}}
  const transport=await setup(page,[...rows,{info:assistant('z_answer','u_029',1700000000040),parts:[reasoning,text('z_answer','z_text','Live response')]}])
  await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
  const viewport=page.locator('#ses .tl'),response=page.locator('[data-part-id="z_text"]')
  await expect(response).toContainText('Live response');await transport.waitForConnection()
  const event=(type:string,properties:Record<string,unknown>)=>transport.send({directory,payload:{type,properties}})
  const delta=(value:string)=>event('message.part.delta',{sessionID,messageID:'z_answer',partID:'z_text',field:'text',delta:value})
  await delta('\n'+('A live line of output.\n'.repeat(50)))
  await expect.poll(()=>viewport.evaluate(el=>el.scrollHeight-el.clientHeight-el.scrollTop)).toBeLessThan(3)
  await viewport.hover();await page.mouse.wheel(0,-650)
  await expect(page.getByRole('button',{name:'Latest activity',exact:true})).toBeVisible()
  await viewport.focus();await page.keyboard.press('Home')
  await expect.poll(()=>viewport.evaluate(el=>el.scrollTop)).toBe(0)
  const reading=await viewport.evaluate(el=>el.scrollTop)
  await delta('\n'+('More output while reading history.\n'.repeat(20)))
  await expect(response).toContainText('More output while reading history.')
  expect(Math.abs(await viewport.evaluate(el=>el.scrollTop)-reading)).toBeLessThan(3)
  await page.getByRole('button',{name:'Latest activity',exact:true}).click()
  await expect.poll(()=>viewport.evaluate(el=>el.scrollHeight-el.clientHeight-el.scrollTop)).toBeLessThan(3)
  // Put the live reasoning in view; sample actual canvas frames, rather than using frames as a readiness shortcut.
  await event('session.status',{sessionID,status:{type:'busy'}})
  const orb=page.locator('[data-part-id="z_reasoning"] canvas')
  await expect(orb).toHaveCount(1);await orb.scrollIntoViewIfNeeded()
  const frames=()=>orb.evaluate(async canvas=>{const values:string[]=[];for(let n=0;n<12;n++){await new Promise(requestAnimationFrame);values.push((canvas as HTMLCanvasElement).toDataURL())}return new Set(values).size})
  await expect.poll(frames).toBeGreaterThan(1)
  await page.emulateMedia({reducedMotion:'reduce'})
  await expect.poll(frames).toBe(1)
  for(let n=0;n<5;n++){
    await event('session.status',{sessionID,status:{type:'idle'}})
    await expect(page.locator('#ses canvas.action-orb')).toHaveCount(0)
    await event('session.status',{sessionID,status:{type:'busy'}})
    await expect(orb).toHaveCount(1)
    expect(await page.locator('#ses canvas.action-orb').count()).toBeLessThanOrEqual(3)
  }
  await event('session.status',{sessionID,status:{type:'idle'}})
  await expect(page.locator('#ses canvas.action-orb')).toHaveCount(0)
})

test('older history keeps the visible message anchored when prepending a page',async({page})=>{
 const rows=Array.from({length:240},(_,n)=>({info:user(`u_${String(n).padStart(4,'0')}`,1700000000000+n),parts:[text(`u_${String(n).padStart(4,'0')}`,`p_${n}`,`History ${n}: `+'Readable history. '.repeat(12))]}))
 await setup(page,rows,[],true)
 await page.goto(`/${base64Encode(directory)}/session/${sessionID}`)
 const viewport=page.locator('#ses .tl'),older=page.locator('.moss-load-older')
 await expect(older).toBeAttached();await viewport.focus();await page.keyboard.press('Home')
 await expect.poll(()=>viewport.evaluate(el=>el.scrollTop)).toBe(0)
 const anchor=viewport.locator('article.user').nth(0),anchorID=await anchor.getAttribute('data-message-id')
 const top=await anchor.evaluate(el=>el.getBoundingClientRect().top)
 await older.click()
 await expect(page.locator(`.tl article[data-message-id="${anchorID}"]`)).toBeAttached()
 await expect.poll(()=>viewport.locator('article.user').count()).toBeGreaterThan(80)
 const preserved=page.locator(`.tl article[data-message-id="${anchorID}"]`)
 await expect.poll(async()=>Math.abs(await preserved.evaluate(el=>el.getBoundingClientRect().top)-top)).toBeLessThan(3)
})
