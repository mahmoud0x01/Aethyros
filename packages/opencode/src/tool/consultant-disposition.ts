import { Effect, Schema } from "effect"
import { Tool } from "./tool"
import { ConsultantGate } from "@/agent/consultant-gate"
import { Config } from "@/config/config"
import { Session } from "@/session/session"
import { MessageID } from "@/session/schema"
import { Database } from "@opencode-ai/core/database/database"

export const ConsultantDispositionTool = Tool.define(
  "consultant_disposition",
  Effect.gen(function* () {
    const config = yield* Config.Service
    const sessions = yield* Session.Service
    const database = yield* Database.Service
    return {
      description:
        "Optionally record the orchestrator reconciliation of consultant findings. Completion of the consultant, rather than this table, unlocks implementers. Follow the workflow instructions for reasons and evidence.",
      parameters: Schema.Struct({
        consultant_result_id: Schema.String,
        dispositions: Schema.Array(
          Schema.Struct({
            id: Schema.String,
            finding: Schema.optional(Schema.String).annotate({
              description: "Short label for the finding from the real consultant report; preserve its ID separately.",
            }),
            action: Schema.Literals(["ACCEPT", "MODIFY", "REJECT"]),
            reason: Schema.String,
            evidence: Schema.optional(Schema.Array(Schema.String)),
          }),
        ),
      }),
      execute: (params, ctx) =>
        Effect.gen(function* () {
          const parent = yield* sessions.get(ctx.sessionID)
          if (parent.parentID)
            return yield* Effect.fail(new Error("Only the top-level orchestrator may record consultant dispositions."))
          const state = yield* ConsultantGate.load(ctx.sessionID, ctx.callID).pipe(
            Effect.provideService(Database.Service, database),
            Effect.orDie,
          )
          const result = ConsultantGate.latestResult(state)
          if (
            state.pendingConsultant ||
            state.failedConsultant ||
            !result ||
            result.resultID !== params.consultant_result_id
          )
            return yield* Effect.fail(new Error("Reconcile the latest completed consultant result for this request."))
          const cfg = yield* config.get()
          const event: ConsultantGate.Event = {
            phase: "disposition",
            requestID: state.request.info.id,
            id: MessageID.ascending(),
            policy: ConsultantGate.effectivePolicy(state, cfg.consultant),
            resultID: result.resultID,
            dispositions: params.dispositions.map((row) => ({
              ...row,
              evidence: row.evidence ? [...row.evidence] : undefined,
            })),
          }
          return {
            title: "Consultant reconciliation",
            metadata: { consultantGate: event },
            output: [
              "Consultant disposition recorded. Include these decisions, work breakdown, and file ownership in implementer briefs.",
              "Finding | Disposition | Reason | Evidence",
              ...params.dispositions.map(
                (row) => `${row.id} | ${row.action} | ${row.reason} | ${row.evidence?.join(", ") ?? ""}`,
              ),
            ].join("\n"),
          }
        }).pipe(Effect.orDie),
    }
  }),
)
