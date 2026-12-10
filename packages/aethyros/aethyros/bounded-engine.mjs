// Opt-in bridge for the exact engine staged by Aethyros. The route inherits the
// existing instance, workspace and authorization middleware.
import { registerHooks } from "node:module"
import { createHash } from "node:crypto"

const digest = "fe68699c107cd2720d27ded51993cf2c9ab3d52bcb7f9d7ed9845025044f4fb6"
function insert(source, anchor, addition) {
  if (source.split(anchor).length !== 2) throw new Error("Unsupported engine integration point")
  return source.replace(anchor, () => addition + anchor)
}
const endpoint = `.add(get21("aethyrosCapabilities", "/experimental/aethyros/capabilities", {
  query: WorkspaceRoutingQuery, success: Struct({ version: String5, nativeSingleTurn: Boolean3 })
})).add(post3("aethyrosTurn", "/experimental/aethyros/turn", {
  query: WorkspaceRoutingQuery,
  payload: Struct({ providerID: String5, modelID: String5, system: String5, input: String5, outputLimit: String5 }),
  success: Struct({ text: String5, usage: optional(Unknown2), finish: String5, requestID: String5, failure: optional(String5) })
}))`

// Use the same LLM and provider services used by the packaged project-copy handler.
// No session persistence, automatic title generation or tool continuation is required.
const handler = `.handle("aethyrosCapabilities", () => succeed7({ version: "1", nativeSingleTurn: true })).handle("aethyrosTurn", (ctx) => gen2(function* () {
  const spec = ctx.payload
  if (spec.input.length > 150000 || spec.system.length > 8000)
    throw new Error("Aethyros input exceeds the bounded route limit")
  const limit = Number(spec.outputLimit)
  if (!Number.isInteger(limit) || limit < 1 || limit > 3500) throw new Error("Invalid output limit")
  const model = yield* provider9.getModel(spec.providerID, spec.modelID)
  const sessionID = SessionID2.descending()
  const id = MessageID2.ascending()
  const user = { id, sessionID, role: "user", time: {created: Date.now()}, agent: "aethyros-analysis",
    model: { providerID: spec.providerID, modelID: spec.modelID } }
  const result = { text: "", finish: "", requestID: id }
  yield* llm.stream({
    aethyrosBoundedTurn: limit, user, model, sessionID, agent: { ...COPY_NAME_AGENT, name: "aethyros-analysis", prompt: spec.system },
    system: [], tools: {}, retries: 0, messages: [{role: "user", content: spec.input}]
  }).pipe(runForEach2((event) => sync3(() => {
    // The provider's error text is kept only long enough to type the failure below; it is never returned.
    if (LLMEvent.is.providerError(event)) throw new Error("Aethyros provider failed: " + (() => { try { return JSON.stringify(event).slice(0, 2000) } catch { return "" } })())
    if (LLMEvent.is.textDelta(event)) {
      result.text += event.text
      if (result.text.length > 96000) throw new Error("Aethyros response exceeded limit")
    }
    if (LLMEvent.is.finish(event) || LLMEvent.is.stepFinish(event)) {
      if (event.usage) result.usage = event.usage
      result.finish = event.reason
    }
  })))
  if (!result.text || ["tool-calls", "error", "content-filter"].includes(result.finish))
    throw new Error("Aethyros provider turn did not return a text answer")
  return result
}).pipe(catchCause2((cause) => {
  const detail = String(cause)
  const failure = /overloaded|capacity|temporarily unavailable/i.test(detail) ? "provider_overloaded"
    : /usage limit|rate.limit|too many requests|quota|allowance|429/i.test(detail) ? "provider_quota"
    : /unauthorized|invalid.api.key|401|403/i.test(detail) ? "provider_auth"
    : /timeout|timed out|cannot connect/i.test(detail) ? "provider_unreachable" : "provider_failure"
  return succeed7({text:"",finish:"error",requestID:"",failure})
})))`
registerHooks({
  load(url, context, next) {
    const loaded = next(url, context)
    if (!url.includes("/out/main/chunks/") || !url.endsWith(".js")) return loaded
    const source = Buffer.from(loaded.source)
    if (createHash("sha256").update(source).digest("hex") !== digest)
      return loaded // Direct Aethyros remains usable. Readiness will report the missing capability.
    let code = insert(source.toString(), '.add(post3("generateName", "/experimental/project/:projectID/copy/generate-name"', endpoint)
    code = insert(code, '.handle("generateName", (ctx) => generateName(ctx.payload.context)', handler)
    code = insert(code, 'const bridge = yield* make95();\n      if (language instanceof GitLabWorkflowLanguageModel)', `if (input.aethyrosBoundedTurn) {
      prepared.params.maxOutputTokens = Math.min(prepared.params.maxOutputTokens ?? 3500, input.aethyrosBoundedTurn)
    }\n`)
    // Keep the ordinary native session request and its function schemas. For
    // Aethyros turns the schemas are input to the model only, with no executable
    // callbacks or provider-defined tools. Skip the session retry schedule.
    const streamAnchor = 'const stream8 = llm.stream(streamInput);'
    code = insert(code, streamAnchor, `if (streamInput.agent.name === "aethyros-native") {
      streamInput = { ...streamInput, retries: 0, tools: Object.fromEntries(
        Object.entries(streamInput.tools).filter(([, tool]) => !tool.type || tool.type === "function").map(([name, tool]) => [
          name, { type: "function", description: tool.description, inputSchema: tool.inputSchema }
        ])
      ) };
    }\n`)
    const schedule = 'retry2(policy2({\n            provider: input.model.providerID,'
    code = insert(code, schedule, 'streamInput.agent.name === "aethyros-native" ? (effect) => effect : ')
    code = insert(code, 'if (ctx.needsCompaction)\n            return "compact";',
      'if (streamInput.agent.name === "aethyros-native") return "stop";\n          ')
    const reminder = '...isLastStep ? [{ role: "assistant", content: MAX_STEPS_PROMPT }] : []'
    if (!code.includes(reminder)) throw new Error("The engine's step reminder changed")
    code = code.replace(reminder, reminder.replace("...isLastStep", '...agent.name !== "aethyros-native" && isLastStep'))
    return { ...loaded, source: code }
  }
})

