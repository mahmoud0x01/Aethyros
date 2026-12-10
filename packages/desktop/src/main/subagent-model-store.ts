import { randomUUID } from "node:crypto"
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises"
import { dirname, join } from "node:path"

export function subagentModelFile(userDataPath: string, env = process.env) {
  return (
    env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE?.trim() ||
    join(env.XDG_STATE_HOME || userDataPath, "opencode", "subagent-model.json")
  )
}

// Atomic rename prevents partial reads; queue the entire read/modify/write to prevent lost role updates.
const pending = new Map<string, Promise<unknown>>()
function update(file: string, action: () => Promise<{ ok: boolean; error?: string }>) {
  const next = (pending.get(file) ?? Promise.resolve()).catch(() => undefined).then(action)
  pending.set(file, next)
  void next
    .finally(() => {
      if (pending.get(file) === next) pending.delete(file)
    })
    .catch(() => undefined)
  return next
}

export function saveSubagentModelFile(file: string, model: unknown, sessionID?: unknown, role?: unknown) {
  return update(file, () => save(file, model, sessionID, role))
}

export function clearSubagentModelFile(file: string, sessionID?: unknown, role?: unknown) {
  return update(file, () => clear(file, sessionID, role))
}

function isValidSubagentPin(value: unknown): value is { providerID: string; modelID: string } {
  if (!value || typeof value !== "object") return false
  const record = value as Record<string, unknown>
  const providerID = record["providerID"]
  const modelID = record["modelID"]
  return typeof providerID === "string" && !!providerID.trim() && typeof modelID === "string" && !!modelID.trim()
}

type SubagentPin = { providerID: string; modelID: string }
type SubagentRoleEntry = { global?: SubagentPin; roles?: Record<string, SubagentPin> }
type SubagentStored = SubagentPin | SubagentRoleEntry | null

type SubagentFileData = {
  default?: SubagentStored
  sessions: Record<string, SubagentStored>
}

/** UI suggestion order (shared with TUI/App). The role set itself is OPEN. */
export const SUBAGENT_ROLES = ["researcher", "consultant", "implementer", "reviewer", "explore", "general"] as const

/** Open role-key pattern (frozen): any non-empty lowercase [a-z0-9_-]{1,32}. */
const SUBAGENT_ROLE_PATTERN = /^[a-z0-9_-]{1,32}$/

function normalizeSubagentRole(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined
  const role = value.trim().toLowerCase()
  if (!role || role === "all") return undefined
  // Open set: any valid role key is preserved (unknown keys are kept, not stripped).
  return SUBAGENT_ROLE_PATTERN.test(role) ? role : undefined
}

function asSubagentRoleEntry(value: unknown): SubagentRoleEntry | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return undefined
  if (isValidSubagentPin(value)) return undefined
  const record = value as Record<string, unknown>
  const out: SubagentRoleEntry = {}
  if (isValidSubagentPin(record["global"])) {
    const global = record["global"] as SubagentPin
    out.global = { providerID: global.providerID, modelID: global.modelID }
  }
  const roles = record["roles"]
  if (roles && typeof roles === "object" && !Array.isArray(roles)) {
    for (const [key, entry] of Object.entries(roles as Record<string, unknown>)) {
      // Open role set: preserve any valid role key (unknown keys kept).
      const role = normalizeSubagentRole(key)
      if (!role) continue
      if (!isValidSubagentPin(entry)) continue
      const pin = entry as SubagentPin
      if (!out.roles) out.roles = {}
      out.roles[role] = { providerID: pin.providerID, modelID: pin.modelID }
    }
  }
  if (!out.global && (!out.roles || Object.keys(out.roles).length === 0)) return undefined
  return out
}

function asSubagentStored(value: unknown): SubagentStored | undefined {
  if (value === null) return null
  if (value === undefined) return undefined
  if (isValidSubagentPin(value)) {
    const pin = value as SubagentPin
    return { providerID: pin.providerID, modelID: pin.modelID }
  }
  return asSubagentRoleEntry(value)
}

function globalOfStored(stored: SubagentStored | undefined): SubagentPin | undefined {
  if (isValidSubagentPin(stored)) {
    const pin = stored as SubagentPin
    return { providerID: pin.providerID, modelID: pin.modelID }
  }
  return asSubagentRoleEntry(stored)?.global
}

// Canonical file shape (matches TUI+server): bare Pin when only a global pin
// exists, RoleEntry when roles exist. Key presence wins: an explicit null
// default must NOT fall back to the legacy `model` slot.
function toStoredShape(
  global: SubagentPin | undefined,
  roles?: Record<string, SubagentPin>,
): SubagentStored | undefined {
  const keys = roles ? Object.keys(roles) : []
  if (global && keys.length === 0) return { providerID: global.providerID, modelID: global.modelID }
  if (!global && keys.length === 0) return undefined
  const entry: SubagentRoleEntry = {}
  if (global) entry.global = { providerID: global.providerID, modelID: global.modelID }
  if (keys.length > 0) {
    entry.roles = Object.fromEntries(keys.map((key) => [key, { ...(roles as Record<string, SubagentPin>)[key] }]))
  }
  return entry
}

const SUBAGENT_MAX_SESSIONS = 500

function normalizeSessionID(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined
  const trimmed = value.trim()
  if (!trimmed) return undefined
  return trimmed.slice(0, 128)
}

function parseSubagentFile(raw: unknown): SubagentFileData {
  const out: SubagentFileData = { sessions: {} }
  try {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return out
    const obj = raw as Record<string, unknown>
    const sessionsRaw = obj["sessions"]
    if (sessionsRaw && typeof sessionsRaw === "object" && !Array.isArray(sessionsRaw)) {
      for (const [key, entry] of Object.entries(sessionsRaw as Record<string, unknown>)) {
        const sid = normalizeSessionID(key)
        if (!sid) continue
        const stored = asSubagentStored(entry)
        if (stored === undefined) continue
        out.sessions[sid] = stored
        if (Object.keys(out.sessions).length >= SUBAGENT_MAX_SESSIONS) break
      }
    }
    const defKey = Object.hasOwn(obj, "default")
    const defRaw = obj["default"]
    const defStored = asSubagentStored(defRaw)
    if (defKey) {
      // Explicit null (inherit) is preserved; no legacy fallback.
      if (defStored !== undefined) out.default = defStored
    } else {
      const legacy = obj["model"]
      if (isValidSubagentPin(legacy)) {
        const pin = legacy as SubagentPin
        out.default = { providerID: pin.providerID, modelID: pin.modelID }
      }
    }
  } catch {
    // Never throw: return best-effort parse.
  }
  return out
}

async function readSubagentFile(file: string): Promise<SubagentFileData> {
  try {
    const text = await readFile(file, "utf8")
    return parseSubagentFile(JSON.parse(text))
  } catch {
    return { sessions: {} }
  }
}

async function writeSubagentFile(file: string, data: SubagentFileData) {
  try {
    const payload: Record<string, unknown> = { version: 2 }
    // Null tombstones are never written: an empty entry means inherit,
    // so dropping it is equivalent and keeps the file tombstone-free.
    if (data.default !== undefined && data.default !== null) {
      payload["default"] = data.default
      // Legacy mirror: global pin only, so old model-only readers keep working.
      const global = globalOfStored(data.default)
      if (global) payload["model"] = { ...global }
    }
    const sessionEntries = Object.entries(data.sessions ?? {}).filter(
      ([, value]) => value !== undefined && value !== null,
    )
    if (sessionEntries.length > 0) {
      payload["sessions"] = Object.fromEntries(sessionEntries)
    }
    await mkdir(dirname(file), { recursive: true })
    const tmp = `${file}.${process.pid}.${randomUUID()}.tmp`
    try {
      await writeFile(tmp, JSON.stringify(payload), "utf8")
      await rename(tmp, file)
    } catch (error) {
      await rm(tmp, { force: true }).catch(() => undefined)
      throw error
    }
    return { ok: true as const }
  } catch (error) {
    return { ok: false as const, error: error instanceof Error ? error.message : String(error) }
  }
}

function evictOldSessions(data: SubagentFileData, keepSid: string) {
  // Tombstones are not live entries: purge them first so they neither count
  // toward the cap nor linger without bound.
  for (const [key, value] of Object.entries(data.sessions)) {
    if (value === null || value === undefined) delete data.sessions[key]
  }
  const keys = Object.keys(data.sessions)
  if (keys.length <= SUBAGENT_MAX_SESSIONS) return
  for (const key of keys) {
    if (Object.keys(data.sessions).length <= SUBAGENT_MAX_SESSIONS) break
    if (key !== keepSid) delete data.sessions[key]
  }
}

async function save(file: string, model: unknown, sessionID?: unknown, role?: unknown) {
  try {
    if (!isValidSubagentPin(model)) return { ok: false as const, error: "invalid model" }
    const pin: SubagentPin = {
      providerID: (model as SubagentPin).providerID,
      modelID: (model as SubagentPin).modelID,
    }
    const data = await readSubagentFile(file)
    const sid = normalizeSessionID(sessionID)
    const normalizedRole = normalizeSubagentRole(role)
    if (sid) {
      const prev = data.sessions[sid]
      const prevGlobal = globalOfStored(prev)
      const prevRoles = asSubagentRoleEntry(prev)?.roles
      if (normalizedRole) {
        const roles = { ...(prevRoles ?? {}), [normalizedRole]: { ...pin } }
        data.sessions[sid] = toStoredShape(prevGlobal, roles) ?? null
      } else {
        data.sessions[sid] = toStoredShape(pin, prevRoles) ?? null
      }
      evictOldSessions(data, sid)
    } else {
      const prevGlobal = globalOfStored(data.default)
      const prevRoles = asSubagentRoleEntry(data.default)?.roles
      if (normalizedRole) {
        const roles = { ...(prevRoles ?? {}), [normalizedRole]: { ...pin } }
        data.default = toStoredShape(prevGlobal, roles) ?? null
      } else {
        data.default = toStoredShape(pin, prevRoles) ?? null
      }
    }
    return await writeSubagentFile(file, data)
  } catch (error) {
    return { ok: false as const, error: error instanceof Error ? error.message : String(error) }
  }
}

async function clear(file: string, sessionID?: unknown, role?: unknown) {
  try {
    const sid = normalizeSessionID(sessionID)
    const normalizedRole = normalizeSubagentRole(role)
    if (!sid) {
      const data = await readSubagentFile(file)
      const prevGlobal = globalOfStored(data.default)
      const prevRoles = asSubagentRoleEntry(data.default)?.roles
      if (normalizedRole) {
        if (!prevRoles?.[normalizedRole]) return { ok: true as const }
        const roles = { ...prevRoles }
        delete roles[normalizedRole]
        const next = toStoredShape(prevGlobal, roles)
        // Empty (no global + no roles) deletes the key instead of a null tombstone.
        if (next) data.default = next
        else delete data.default
      } else {
        if (prevRoles && Object.keys(prevRoles).length > 0) {
          // Global-only clear: keep role pins (TUI shape).
          data.default = { roles: { ...prevRoles } }
        } else {
          delete data.default
        }
      }
      if ((data.default === undefined || data.default === null) && Object.keys(data.sessions).length === 0) {
        await rm(file, { force: true })
        return { ok: true as const }
      }
      return await writeSubagentFile(file, data)
    }
    const data = await readSubagentFile(file)
    const prev = data.sessions[sid]
    if (prev === undefined) return { ok: true as const }
    if (normalizedRole) {
      const prevGlobal = globalOfStored(prev)
      const prevRoles = asSubagentRoleEntry(prev)?.roles
      if (!prevRoles?.[normalizedRole]) return { ok: true as const }
      const roles = { ...prevRoles }
      delete roles[normalizedRole]
      const next = toStoredShape(prevGlobal, roles)
      // Empty (no global + no roles) deletes the key instead of a null tombstone.
      if (next) data.sessions[sid] = next
      else delete data.sessions[sid]
    } else {
      const prevRoles = asSubagentRoleEntry(prev)?.roles
      if (prevRoles && Object.keys(prevRoles).length > 0) {
        // Global-only clear: keep role pins.
        data.sessions[sid] = { roles: { ...prevRoles } }
      } else {
        delete data.sessions[sid]
      }
    }
    if ((data.default === undefined || data.default === null) && Object.keys(data.sessions).length === 0) {
      await rm(file, { force: true })
      return { ok: true as const }
    }
    return await writeSubagentFile(file, data)
  } catch (error) {
    return { ok: false as const, error: error instanceof Error ? error.message : String(error) }
  }
}
