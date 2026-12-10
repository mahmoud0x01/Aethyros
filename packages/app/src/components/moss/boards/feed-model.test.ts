import { expect, test } from "bun:test"
import type { Message, Part, ToolPart } from "@opencode-ai/sdk/v2"
import type { SessionMessageInfo } from "@opencode-ai/client/promise"
import { normalizeSessionMessages } from "@/utils/session-message"
import { contextGroups, feedMessages, feedParts } from "./feed-model"

test("deduplicates only identical message identities, preserving intentional repeated text", () => {
  const user = (id: string, created: number): Message => ({ id, sessionID: "s", role: "user", time: { created }, agent: "build", model: { providerID: "p", modelID: "m" } })
  expect(feedMessages([user("a", 1), user("b", 3), user("a", 2)]).map((message) => [message.id, message.time.created])).toEqual([["a", 2], ["b", 3]])
})

test("uses durable V2 content order for text, tools and reasoning instead of lexical projected IDs", () => {
  const source: SessionMessageInfo[] = [
    { id: "u", type: "user", text: "go", time: { created: 1 } },
    { id: "a", type: "assistant", agent: "build", model: { id: "m", providerID: "p" }, time: { created: 2 }, content: [
      { type: "text", text: "before" },
      { id: "tool", type: "tool", name: "bash", time: { created: 3, ran: 3, completed: 4 }, state: { status: "completed", input: { command: "pwd" }, content: [{ type: "text", text: "/repo" }] } },
      { type: "reasoning", text: "next" },
      { type: "text", text: "after" },
    ] },
  ]
  const normalized = normalizeSessionMessages("s", source)
  const message = normalized.messages.find((message) => message.id === "a")!
  const parts = normalized.parts.get(message.id)!.toSorted((a,b) => a.id.localeCompare(b.id))
  expect(feedParts(message, parts, source[1]).map((part) => part.id)).toEqual(["a:text:0", "tool", "a:reasoning:0", "a:text:1"])
})

test("context groups retain chronological individual tools and failures across boundaries", () => {
  const tool = (id: string, name: string): ToolPart => ({id,messageID:"a",sessionID:"s",type:"tool",tool:name,callID:id,state:{status:"completed",input:{},metadata:{},title:name,output:`full ${id}`,time:{start:1,end:2}}})
  const failed: ToolPart = {...tool("failed", "grep"),state:{status:"error",input:{pattern:"x"},error:"Permission denied",time:{start:1,end:2}}}
  const text: Part = {id:"answer",messageID:"a",sessionID:"s",type:"text",text:"Intermediate answer"}
  const parts: Part[] = [tool("read","read"),failed,text,tool("shell","bash"),tool("search","websearch"),tool("list","list"),tool("child","task")]
  const groups = contextGroups(parts)
  expect(groups.map(group=>group.map(part=>part.id))).toEqual([["read","failed"],["answer"],["shell","search","list"],["child"]])
  expect(groups.flat()).toEqual(parts)
  expect(groups[0][1]).toBe(failed)
  expect(groups[0][0].type === "tool" && groups[0][0].state.status === "completed" && groups[0][0].state.output).toBe("full read")
})
