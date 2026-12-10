// Shared pure presentation helpers for the moss design boards. Keep this file
// free of component logic, server/SDK imports, and Solid context access: wave-2
// boards call the status mappers with `language.t` from `@/context/language`.
// Label keys must exist in `src/i18n/en.ts` (English is the runtime fallback).

const SESSION_LABEL_KEYS = {
  idle: "moss.session.status.idle",
  working: "moss.session.status.working",
  retry: "moss.session.status.retry",
} as const

const MCP_LABEL_KEYS = {
  connected: "moss.mcp.status.connected",
  needsAuth: "moss.mcp.status.needsAuth",
  failed: "moss.mcp.status.failed",
  disabled: "moss.mcp.status.disabled",
} as const

type SessionLabelKey = (typeof SESSION_LABEL_KEYS)[keyof typeof SESSION_LABEL_KEYS]
type McpLabelKey = (typeof MCP_LABEL_KEYS)[keyof typeof MCP_LABEL_KEYS]

export type MossLabelKey = SessionLabelKey | McpLabelKey

// Translator-shaped so call sites pass `language.t` directly.
export type TranslateFn = (key: MossLabelKey) => string

export type MossSessionCode = "idle" | "working" | "retry"
export type MossMcpCode = "connected" | "needsAuth" | "failed" | "disabled"

// Session status as reported by the server. `next` is seconds until the next
// retry attempt, when applicable.
export type SessionStatusInput = {
  type: "idle" | "busy" | "retry"
  attempt?: number
  message?: string
  next?: number
} | undefined

// MCP status follows the server union ("connected" | "failed" | "needs_auth" |
// "needs_client_registration" | "disabled" | "pending") surfaced with a raw
// error detail when present.
export type McpStatusInput = { status: string; error?: string } | string | undefined

const SESSION_MAPPINGS: Record<
  NonNullable<SessionStatusInput>["type"],
  { code: MossSessionCode; labelKey: SessionLabelKey }
> = {
  idle: { code: "idle", labelKey: SESSION_LABEL_KEYS.idle },
  busy: { code: "working", labelKey: SESSION_LABEL_KEYS.working },
  retry: { code: "retry", labelKey: SESSION_LABEL_KEYS.retry },
}

export function mapSessionStatus(status: SessionStatusInput, t: TranslateFn): { code: MossSessionCode; label: string } {
  if (!status) return { code: "idle", label: t(SESSION_LABEL_KEYS.idle) }
  return { code: SESSION_MAPPINGS[status.type].code, label: t(SESSION_MAPPINGS[status.type].labelKey) }
}

export function mapMcpStatus(
  name: string,
  status: McpStatusInput,
  t: TranslateFn,
): { code: MossMcpCode; label: string; reason?: string } {
  const raw = typeof status === "string" || !status ? status : status.status
  const reason = typeof status === "object" ? status?.error : undefined
  switch (raw) {
    case "connected":
      return { code: "connected", label: t(MCP_LABEL_KEYS.connected) }
    case "needs_auth":
    case "needs_client_registration":
      return { code: "needsAuth", label: t(MCP_LABEL_KEYS.needsAuth), reason }
    case "disabled":
      return { code: "disabled", label: t(MCP_LABEL_KEYS.disabled) }
    default:
      // Anything unrecognized (missing, pending, failed without detail) maps to
      // "failed" and carries the raw reason so the board can render it as-is.
      return { code: "failed", label: t(MCP_LABEL_KEYS.failed), reason }
  }
}

export function fmtTokens(n: number | undefined) {
  if (n === undefined || !Number.isFinite(n) || n < 0) return "—"
  if (n < 1000) return String(Math.round(n))
  const k = n / 1000
  if (k >= 100) return `${Math.round(k)}k`
  return `${k.toFixed(1)}k`
}

export function fmtCost(usd: number | undefined) {
  if (usd === undefined || !Number.isFinite(usd)) return "—"
  return `${usd < 0 ? "-" : ""}$${Math.abs(usd).toFixed(2)}`
}

export function fmtTimer(sec: number | undefined) {
  if (sec === undefined || !Number.isFinite(sec) || sec < 0) return "—"
  const seconds = Math.floor(sec)
  if (seconds < 60) return `${seconds}s`
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes}m ${String(seconds % 60).padStart(2, "0")}s`
  const hours = Math.floor(minutes / 60)
  return `${hours}h ${String(minutes % 60).padStart(2, "0")}m`
}
