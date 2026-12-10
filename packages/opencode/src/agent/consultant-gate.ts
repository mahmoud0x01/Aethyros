import { SessionV1 } from "@opencode-ai/core/v1/session"
import { Effect } from "effect"
import { MessageV2 } from "@/session/message-v2"
import { SessionID } from "@/session/schema"
import type { Config } from "@/config/config"

export const SAME_MODEL_WARNING = "SAME-MODEL CONSULTANT (reduced diversity)"
export type Verdict = "PROCEED" | "PROCEED_WITH_CHANGES" | "BLOCK"
export type Finding = { id: string; severity: "blocker" | "high" | "medium" | "low" }
export type Disposition = {
  id: string
  finding?: string
  action: "ACCEPT" | "MODIFY" | "REJECT"
  reason: string
  evidence?: readonly string[]
}
export type Policy = ReturnType<typeof policy>
export type Event = {
  requestID: string
  id: string
  phase: "research" | "consultant" | "disposition"
  policy: Policy
  researchID?: string
  resultID?: string
  verdict?: Verdict
  findings?: Finding[]
  report?: string
  sameModel?: boolean
  critique?: boolean
  reusedResearch?: boolean
  dispositions?: Disposition[]
}
export type State = {
  request: SessionV1.WithParts
  events: Event[]
  research: { event: Event; output: string }[]
  pendingConsultant: boolean
  failedConsultant: boolean
  critiqueUsed: boolean
}

export function policy(config?: Config.Info["consultant"]) {
  return {
    enabled: config?.enabled ?? true,
    required: config?.required ?? true,
    allow_same_model: config?.allow_same_model ?? false,
    max_steps: config?.max_steps ?? 25,
    max_output_words: config?.max_output_words ?? 1500,
    max_block_loops: config?.max_block_loops ?? 2,
  }
}

// Read metadata for display only. A normal child completion is enough, regardless of formatting.
export function report(text: string) {
  const plain = text.replace(/[*`#]/g, "")
  const verdict = /\bCONSULTANT_VERDICT\s*:\s*(PROCEED_WITH_CHANGES|PROCEED|BLOCK)\b/i
    .exec(plain)?.[1]
    ?.toUpperCase() as Verdict | undefined
  const findings = [...plain.matchAll(/\b(F[1-9]\d*)\b[^\n]*?\b(blocker|high|medium|low)\b/gi)].map((match) => ({
    id: match[1].toUpperCase(),
    severity: match[2].toLowerCase() as Finding["severity"],
  }))
  return { verdict, findings: [...new Map(findings.map((finding) => [finding.id, finding])).values()], report: text }
}

export function latestResult(state: State) {
  return state.events.findLast((event) => event.phase === "consultant")
}

export function effectivePolicy(state: State, config?: Config.Info["consultant"]) {
  // Latch user policy at the first research result; a tool cannot waive an active gate mid-request.
  return state.events[0]?.policy ?? policy(config)
}

export function assertConsultation(state: State, config: Policy, critique: boolean, reusedResearch = false) {
  if (!config.enabled) throw new Error("Consultant is disabled by user config.")
  if (!state.research.length && !reusedResearch)
    throw new Error("Consultant requires a completed foreground researcher report for this user request.")
  if (state.pendingConsultant)
    throw new Error("A consultant is already running for this request. Wait for its foreground result.")
  if (critique && (!latestResult(state) || state.critiqueUsed)) {
    throw new Error("Critique is allowed once per request, after a completed consultant report.")
  }
}

export function assertImplementation(state: State, config: Policy) {
  if (!config.enabled || !config.required) return
  const result = latestResult(state)
  if (state.pendingConsultant) throw new Error("Implementer rejected: wait for the foreground consultant.")
  if (state.failedConsultant)
    throw new Error("Implementer rejected: the latest consultant failed. Obtain a completed consultant result.")
  if (!result)
    throw new Error("Implementer rejected: completed research and consultant are mandatory for substantial tasks.")
  if (result.researchID !== state.research.at(-1)?.event.id)
    throw new Error("Implementer rejected: research changed; re-run the consultant.")
}

// V2 asks the orchestrator to judge evidence quality instead of forcing a new cycle.
export function implementationAdvice(state: State, config: Policy, decision?: "proceed", reason?: string) {
  const result = latestResult(state)
  const concerns =
    !config.enabled || !config.required
      ? []
      : [
          ...(!state.research.length && !result?.reusedResearch
            ? ["No completed research report for this request."]
            : []),
          ...(!result ? ["No completed Consultant report for this request."] : []),
          ...(state.pendingConsultant ? ["A Consultant is still running."] : []),
          ...(state.failedConsultant
            ? ["The latest Consultant attempt failed; an earlier report may still be relevant."]
            : []),
          ...(result && result.researchID !== state.research.at(-1)?.event.id
            ? ["Research changed after the Consultant report; assess whether the change affects this implementation."]
            : []),
          ...(result?.verdict === "BLOCK"
            ? ["The Consultant raised blocking concerns; assess their evidence and disposition."]
            : []),
        ]
  const decisionReason = decision === "proceed" ? reason?.trim() : undefined
  return { concerns, decisionRequired: concerns.length > 0 && !decisionReason, decisionReason }
}

export function originalRequest(request: SessionV1.WithParts) {
  return request.parts
    .flatMap((part) =>
      part.type === "text" && !part.synthetic ? [part.text] : part.type === "subtask" ? [part.prompt] : [],
    )
    .join("\n")
}

export function stateFromMessages(messages: SessionV1.WithParts[], currentCallID?: string): State {
  const requestIndex = messages.findLastIndex(
    (message) =>
      message.info.role === "user" &&
      (message.parts.length === 0 ||
        message.parts.some(
          (part) => part.type === "file" || part.type === "subtask" || (part.type === "text" && !part.synthetic),
        )),
  )
  const request = messages[requestIndex]
  if (!request) throw new Error("No original user request found for the consultant gate.")
  const completed = messages
    .slice(requestIndex + 1)
    .flatMap((message) => (message.info.role === "assistant" ? message.parts : []))
    .filter(
      (part): part is SessionV1.ToolPart =>
        part.type === "tool" &&
        ["task", "consultant_disposition"].includes(part.tool) &&
        part.state.status === "completed",
    )
  completed.sort(
    (a, b) =>
      (a.state.status === "completed" ? a.state.time.end : 0) -
        (b.state.status === "completed" ? b.state.time.end : 0) || a.id.localeCompare(b.id),
  )
  const consultations = messages
    .slice(requestIndex + 1)
    .flatMap((message) => message.parts)
    .filter(
      (part): part is SessionV1.ToolPart =>
        part.type === "tool" &&
        part.tool === "task" &&
        part.state.input.subagent_type === "consultant" &&
        part.callID !== currentCallID,
    )
  consultations.sort((a, b) => {
    const end = (part: SessionV1.ToolPart) =>
      part.state.status === "completed" || part.state.status === "error" ? part.state.time.end : Infinity
    return end(a) - end(b) || a.id.localeCompare(b.id)
  })
  const entries = completed.flatMap((part) => {
    if (part.state.status !== "completed") return []
    const event = part.state.metadata.consultantGate as Event | undefined
    if (!event || event.requestID !== request.info.id) return []
    return [{ event, output: event.phase === "research" ? (event.report ?? part.state.output) : part.state.output }]
  })
  return {
    request,
    events: entries.map((entry) => entry.event),
    research: entries.filter((entry) => entry.event.phase === "research"),
    pendingConsultant: consultations.some((part) => part.state.status === "pending" || part.state.status === "running"),
    failedConsultant: consultations.at(-1)?.state.status === "error",
    critiqueUsed: consultations.some((part) => part.state.input.consultant_mode === "critique"),
  }
}

export const load = Effect.fn("ConsultantGate.load")(function* (sessionID: SessionID, currentCallID?: string) {
  const messages: SessionV1.WithParts[] = []
  let before: string | undefined
  while (true) {
    const next = yield* MessageV2.page({ sessionID, limit: 50, before })
    messages.unshift(...next.items)
    if (
      !next.more ||
      !next.cursor ||
      next.items.some(
        (message) =>
          message.info.role === "user" &&
          (message.parts.length === 0 ||
            message.parts.some(
              (part) => part.type === "file" || part.type === "subtask" || (part.type === "text" && !part.synthetic),
            )),
      )
    )
      break
    before = next.cursor
  }
  return stateFromMessages(messages, currentCallID)
})

export * as ConsultantGate from "./consultant-gate"
