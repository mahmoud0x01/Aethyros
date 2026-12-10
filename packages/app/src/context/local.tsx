import { createSimpleContext } from "@opencode-ai/ui/context"
import { base64Encode } from "@opencode-ai/core/util/encode"
import { useParams } from "@solidjs/router"
import { batch, createEffect, createMemo, startTransition } from "solid-js"
import { createStore, reconcile } from "solid-js/store"
import { useModels } from "@/context/models"
import { useSettings } from "@/context/settings"
import { useProviders } from "@/hooks/use-providers"
import { resolveDefaultModel } from "@/hooks/provider-catalog"
import { Persist, persisted } from "@/utils/persist"
import { showToast } from "@/utils/toast"
import { hasCustomAgent, resolveAgent } from "./local-agent"
import { cycleModelVariant, getConfiguredAgentVariant, resolveModelVariant } from "./model-variant"
import { useSDK } from "./sdk"
import { useSync } from "./sync"
import { useServerSDK } from "./server-sdk"
import { ScopedKey, type ServerScope } from "@/utils/server-scope"

export type ModelKey = { providerID: string; modelID: string; variant?: string }
export type SubagentModelKey = { providerID: string; modelID: string }
export const SUBAGENT_ROLES = ["researcher", "consultant", "implementer", "reviewer", "explore", "general"] as const
export type SubagentRole = (typeof SUBAGENT_ROLES)[number]
export type SubagentRoleEntry = { global?: SubagentModelKey; roles?: Record<string, SubagentModelKey> }
export type SubagentStored = SubagentModelKey | SubagentRoleEntry | null

type State = {
  agent?: string
  model?: ModelKey
  variant?: string | null
}

type Saved = {
  session: Record<string, State | undefined>
}

const WORKSPACE_KEY = "__workspace__"
const handoff = new Map<string, State>()

const handoffKey = (scope: ServerScope, dir: string, id: string) => ScopedKey.from(scope, dir, id)

const migrate = (value: unknown) => {
  if (!value || typeof value !== "object") return { session: {} }

  const item = value as {
    session?: Record<string, State | undefined>
    pick?: Record<string, State | undefined>
  }

  if (item.session && typeof item.session === "object") return { session: item.session }
  if (!item.pick || typeof item.pick !== "object") return { session: {} }

  return {
    session: Object.fromEntries(Object.entries(item.pick).filter(([key]) => key !== WORKSPACE_KEY)),
  }
}

const clone = (value: State | undefined) => {
  if (!value) return
  return {
    ...value,
    model: value.model ? { ...value.model } : undefined,
  } satisfies State
}

export const { use: useLocal, provider: LocalProvider } = createSimpleContext({
  name: "Local",
  init: () => {
    const params = useParams()
    const sdk = useSDK()
    const sync = useSync()
    const serverSDK = useServerSDK()
    const providers = useProviders(() => sdk().directory)
    const models = useModels()
    const settings = useSettings()

    const id = createMemo(() => params.id || undefined)
    const list = createMemo(() => sync().data.agent.filter((item) => item.mode !== "subagent" && !item.hidden))
    const agentsVisible = createMemo(() => settings.visibility.customAgents() || hasCustomAgent(list()))
    const connected = createMemo(() => new Set(providers.connected().map((item) => item.id)))

    const [saved, setSaved, , savedReady] = persisted(
      {
        ...Persist.serverWorkspace(serverSDK().scope, sdk().directory, "model-selection", ["model-selection.v1"]),
        migrate,
      },
      createStore<Saved>({
        session: {},
      }),
    )

    const [store, setStore] = createStore<{
      current?: string
      draft?: State
      promoting?: State
      last?: {
        type: "agent" | "model" | "variant"
        agent?: string
        model?: ModelKey | null
        variant?: string | null
      }
    }>({
      current: list()[0]?.name,
      draft: undefined,
      last: undefined,
    })

    const validModel = (model: ModelKey) => {
      const provider = providers.all().get(model.providerID)
      return !!provider?.models[model.modelID] && connected().has(model.providerID)
    }

    const firstModel = (...items: Array<() => ModelKey | undefined>) => {
      for (const item of items) {
        const model = item()
        if (!model) continue
        if (validModel(model)) return model
      }
    }

    const pickAgent = (name: string | undefined) => {
      return resolveAgent(list(), name)
    }

    createEffect(() => {
      const items = list()
      if (items.length === 0) {
        if (store.current !== undefined) setStore("current", undefined)
        return
      }
      if (items.some((item) => item.name === store.current)) return
      setStore("current", items[0]?.name)
    })

    const scope = createMemo<State | undefined>(() => {
      const session = id()
      if (!session) return store.draft ?? store.promoting
      return saved.session[session] ?? handoff.get(handoffKey(serverSDK().scope, sdk().directory, session))
    })

    createEffect(() => {
      const session = id()
      if (!session) return

      const key = handoffKey(serverSDK().scope, sdk().directory, session)
      const next = handoff.get(key)
      if (!next) return
      if (saved.session[session] !== undefined) {
        handoff.delete(key)
        setStore("promoting", undefined)
        return
      }

      setSaved("session", session, clone(next))
      handoff.delete(key)
      setStore("promoting", undefined)
    })

    const configuredModel = () => {
      const model = resolveDefaultModel(providers.defaultModel(), sync().data.config.model)
      if (!model) return
      if (validModel(model)) return model
    }

    const recentModel = () => {
      for (const item of models.recent.list()) {
        if (validModel(item)) return item
      }
    }

    const defaultModel = () => {
      const defaults = providers.default()
      for (const provider of providers.connected()) {
        const configured = defaults[provider.id]
        if (configured) {
          const model = { providerID: provider.id, modelID: configured }
          if (validModel(model)) return model
        }

        const first = Object.values(provider.models)[0]
        if (!first) continue
        const model = { providerID: provider.id, modelID: first.id }
        if (validModel(model)) return model
      }
    }

    const fallback = createMemo<ModelKey | undefined>(() => configuredModel() ?? recentModel() ?? defaultModel())

    const agent = {
      list,
      visible: agentsVisible,
      current() {
        return pickAgent(agentsVisible() ? (scope()?.agent ?? store.current) : "build")
      },
      set(name: string | undefined) {
        const item = pickAgent(name)
        if (!item) {
          setStore("current", undefined)
          return
        }

        batch(() => {
          setStore("current", item.name)
          setStore("last", {
            type: "agent",
            agent: item.name,
            model: item.model,
            variant: item.variant ?? null,
          })
          const prev = scope()
          const next = {
            agent: item.name,
            model: item.model ?? prev?.model,
            variant: item.variant ?? prev?.variant,
          } satisfies State
          const session = id()
          if (session) {
            setSaved("session", session, next)
            return
          }
          setStore("draft", next)
        })
      },
      move(direction: 1 | -1) {
        const items = list()
        if (items.length === 0) {
          setStore("current", undefined)
          return
        }

        let next = items.findIndex((item) => item.name === agent.current()?.name) + direction
        if (next < 0) next = items.length - 1
        if (next >= items.length) next = 0
        const item = items[next]
        if (!item) return
        agent.set(item.name)
      },
    }

    const current = () => {
      const item = firstModel(
        () => scope()?.model,
        () => agent.current()?.model,
        fallback,
      )
      if (!item) return
      return models.find(item)
    }

    const configured = () => {
      const item = agent.current()
      const model = current()
      if (!item || !model) return
      return getConfiguredAgentVariant({
        agent: { model: item.model, variant: item.variant },
        model: { providerID: model.provider.id, modelID: model.id, variants: model.variants },
      })
    }

    const selected = () => scope()?.variant

    const snapshot = () => {
      const model = current()
      return {
        agent: agent.current()?.name,
        model: model ? { providerID: model.provider.id, modelID: model.id } : undefined,
        variant: selected(),
      } satisfies State
    }

    const write = (next: Partial<State>) => {
      const state = {
        ...(scope() ?? { agent: agent.current()?.name }),
        ...next,
      } satisfies State

      const session = id()
      if (session) {
        setSaved("session", session, state)
        return
      }
      setStore("draft", state)
    }

    const recent = createMemo(() => models.recent.list().map(models.find).filter(Boolean))

    const model = {
      ready: models.ready,
      current,
      recent,
      list: models.list,
      cycle(direction: 1 | -1) {
        const items = recent()
        const item = current()
        if (!item) return

        const index = items.findIndex((entry) => entry?.provider.id === item.provider.id && entry?.id === item.id)
        if (index === -1) return

        let next = index + direction
        if (next < 0) next = items.length - 1
        if (next >= items.length) next = 0

        const entry = items[next]
        if (!entry) return
        model.set({ providerID: entry.provider.id, modelID: entry.id })
      },
      set(item: ModelKey | undefined, options?: { recent?: boolean }) {
        startTransition(() =>
          batch(() => {
            setStore("last", {
              type: "model",
              agent: agent.current()?.name,
              model: item ?? null,
              variant: selected(),
            })
            write({ model: item })
            if (!item) return
            models.setVisibility(item, true)
            if (!options?.recent) return
            models.recent.push(item)
          }),
        )
      },
      visible(item: ModelKey) {
        return models.visible(item)
      },
      setVisibility(item: ModelKey, visible: boolean) {
        models.setVisibility(item, visible)
      },
      variant: {
        configured,
        selected,
        current() {
          const resolved = resolveModelVariant({
            variants: this.list(),
            selected: this.selected(),
            configured: this.configured(),
          })
          if (resolved) return resolved
          const model = current()
          if (!model) return
          const saved = models.variant.get({ providerID: model.provider.id, modelID: model.id })
          if (saved && this.list().includes(saved)) return saved
        },
        list() {
          const item = current()
          if (!item?.variants) return []
          return Object.keys(item.variants)
        },
        set(value: string | undefined) {
          startTransition(() =>
            batch(() => {
              const model = current()
              setStore("last", {
                type: "variant",
                agent: agent.current()?.name,
                model: model ? { providerID: model.provider.id, modelID: model.id } : null,
                variant: value ?? null,
              })
              write({ variant: value ?? null })
              if (model) {
                models.variant.set({ providerID: model.provider.id, modelID: model.id }, value ?? undefined)
              }
            }),
          )
        },
        cycle() {
          const items = this.list()
          if (items.length === 0) return
          this.set(
            cycleModelVariant({
              variants: items,
              selected: this.selected(),
              configured: this.configured(),
            }),
          )
        },
      },
    }

    /** Open role-key pattern (frozen): any non-empty lowercase [a-z0-9_-]{1,32}.
     * The exported SUBAGENT_ROLES list stays only as UI suggestion order;
     * unknown role keys are preserved everywhere (no stripping/data loss). */
    const SUBAGENT_ROLE_PATTERN = /^[a-z0-9_-]{1,32}$/
    type SubagentRoleEntry = { global?: SubagentModelKey; roles?: Record<string, SubagentModelKey> }
    /** v2 stored value: bare pin (legacy/global), per-role entry, or explicit inherit. */
    type SubagentStored = SubagentModelKey | SubagentRoleEntry | null
    type SubagentSessions = Record<string, SubagentStored>
    type SubagentSaved = {
      version: 1 | 2
      default?: SubagentStored
      sessions?: SubagentSessions
      /** Legacy global pin; read as default fallback. */
      model?: SubagentModelKey
    }

    const asSubagentPin = (value: unknown): SubagentModelKey | undefined => {
      if (!value || typeof value !== "object" || Array.isArray(value)) return undefined
      const record = value as Record<string, unknown>
      const providerID = record["providerID"]
      const modelID = record["modelID"]
      if (typeof providerID !== "string" || typeof modelID !== "string") return undefined
      if (!providerID.trim() || !modelID.trim()) return undefined
      return { providerID: providerID.trim(), modelID: modelID.trim() }
    }

    const normalizeSubagentRole = (value: unknown): string | undefined => {
      if (typeof value !== "string") return undefined
      const role = value.trim().toLowerCase()
      if (!role || role === "all") return undefined
      return SUBAGENT_ROLE_PATTERN.test(role) ? role : undefined
    }

    const asSubagentRoleEntry = (value: unknown): SubagentRoleEntry | undefined => {
      if (!value || typeof value !== "object" || Array.isArray(value)) return undefined
      const record = value as Record<string, unknown>
      const out: SubagentRoleEntry = {}
      const global = asSubagentPin(record["global"]) ?? (record["roles"] ? asSubagentPin(value) : undefined)
      if (global) out.global = global
      const roles = record["roles"]
      if (roles && typeof roles === "object" && !Array.isArray(roles)) {
        for (const [key, entry] of Object.entries(roles as Record<string, unknown>)) {
          // Open role set: preserve any valid role key (unknown keys kept).
          const role = normalizeSubagentRole(key)
          if (!role) continue
          const pin = asSubagentPin(entry)
          if (!pin) continue
          if (!out.roles) out.roles = {}
          out.roles[role] = pin
        }
      }
      if (!out.global && (!out.roles || Object.keys(out.roles).length === 0)) return undefined
      return out
    }

    const asSubagentStored = (value: unknown): SubagentStored | undefined => {
      if (value === null) return null
      if (value === undefined) return undefined
      // Older merging writes left bare-pin fields alongside role entries.
      // Recover those roles before considering the legacy pin shape.
      return asSubagentRoleEntry(value) ?? asSubagentPin(value)
    }

    const resolveStoredPin = (stored: SubagentStored | undefined, role?: string): SubagentModelKey | undefined => {
      if (!stored) return undefined
      const pin = asSubagentPin(stored)
      if (pin) return pin
      const entry = asSubagentRoleEntry(stored)
      if (!entry) return undefined
      const normalized = role ? normalizeSubagentRole(role) : undefined
      // normalizeSubagentRole maps "all"/invalid to undefined (global).
      // A valid role falls back to the global pin like the server (role ?? global).
      if (normalized) return entry.roles?.[normalized] ?? entry.global
      return entry.global
    }

    // Canonical file shape (matches TUI+server): bare Pin when only a global
    // pin exists, RoleEntry when roles exist, null when empty. Legacy `model`
    // mirrors the global pin. Key presence wins: an explicit null default
    // must NOT fall back to the legacy `model` slot.
    const toStoredShape = (
      global: SubagentModelKey | undefined,
      roles?: Record<string, SubagentModelKey>,
    ): SubagentStored | undefined => {
      const keys = roles ? Object.keys(roles) : []
      if (global && keys.length === 0) return { providerID: global.providerID, modelID: global.modelID }
      if (!global && keys.length === 0) return undefined
      const entry: SubagentRoleEntry = {}
      if (global) entry.global = { providerID: global.providerID, modelID: global.modelID }
      if (keys.length > 0) {
        entry.roles = Object.fromEntries(keys.map((key) => [key, { ...(roles as Record<string, SubagentModelKey>)[key] }]))
      }
      return entry
    }

    const normalizeStoredShape = (stored: SubagentStored): SubagentStored => {
      if (stored === null) return null
      const pin = asSubagentPin(stored)
      if (pin) return pin
      const entry = asSubagentRoleEntry(stored)
      if (!entry) return null
      return toStoredShape(entry.global, entry.roles) ?? null
    }

    const migrateSubagent = (value: unknown): SubagentSaved => {
      const empty: SubagentSaved = { version: 2, sessions: {} }
      if (!value || typeof value !== "object" || Array.isArray(value)) return empty
      const obj = value as Record<string, unknown>
      const out: SubagentSaved = { version: 2, sessions: {} }
      if (Object.hasOwn(obj, "default")) {
        const defStored = asSubagentStored(obj["default"])
        // Explicit null (inherit) is preserved; bare Pin stays a bare Pin.
        out.default = defStored === undefined ? undefined : defStored === null ? null : normalizeStoredShape(defStored)
      } else {
        const legacy = asSubagentPin(obj["model"])
        if (legacy) out.default = { providerID: legacy.providerID, modelID: legacy.modelID }
      }
      const sessions = obj["sessions"]
      if (sessions && typeof sessions === "object" && !Array.isArray(sessions)) {
        for (const [key, entry] of Object.entries(sessions as Record<string, unknown>)) {
          const sid = typeof key === "string" ? key.trim().slice(0, 128) : ""
          if (!sid) continue
          if (entry === null) {
            out.sessions![sid] = null
            continue
          }
          if (entry === undefined) continue
          const stored = asSubagentStored(entry)
          if (stored === undefined) continue
          // Preserve canonical shape: bare Pin stays bare, null stays null.
          out.sessions![sid] = stored === null ? null : normalizeStoredShape(stored)
          if (Object.keys(out.sessions!).length >= 500) break
        }
      }
      return out
    }

    const [subagentSaved, setSubagentSaved, , subagentReady] = persisted(
      { ...Persist.global("subagent-model"), migrate: migrateSubagent },
      createStore<SubagentSaved>({ version: 2, sessions: {} }),
    )

    const validSubagentModel = (value: SubagentModelKey) => {
      if (!value.providerID.trim() || !value.modelID.trim()) return false
      return !!providers.all().get(value.providerID)?.models[value.modelID]
    }

    type SubagentModelBridge = {
      subagentModelSave?: (
        model: SubagentModelKey,
        sessionID?: string,
        role?: string,
      ) => Promise<{ ok: boolean; error?: string } | undefined | null>
      subagentModelClear?: (
        sessionID?: string,
        role?: string,
      ) => Promise<{ ok: boolean; error?: string } | undefined | null>
    }

    const subagentBridge = (): SubagentModelBridge | undefined => {
      try {
        return (window as unknown as { api?: SubagentModelBridge }).api
      } catch {
        return undefined
      }
    }

    const normalizeSubagentSessionID = (value: string | undefined): string | undefined => {
      if (typeof value !== "string") return undefined
      const trimmed = value.trim()
      if (!trimmed) return undefined
      return trimmed.slice(0, 128)
    }

    const mirrorSubagentSave = (value: SubagentModelKey, sessionID?: string, role?: string) => {
      try {
        const save = subagentBridge()?.subagentModelSave
        if (!save) return
        const sid = normalizeSubagentSessionID(sessionID)
        const normalizedRole = normalizeSubagentRole(role)
        void Promise.resolve()
          .then(() =>
            save({ providerID: value.providerID, modelID: value.modelID }, sid, normalizedRole),
          )
          .then((result) => {
            if (result && typeof result === "object" && "ok" in result && !result.ok) {
              showToast(`Could not mirror subagent model to server file${result.error ? `: ${result.error}` : ""}`)
            }
          })
          .catch(() => {
            showToast("Could not mirror subagent model to server file")
          })
      } catch {
        // Never break set on mirror failure.
      }
    }

    const mirrorSubagentClear = (sessionID?: string, role?: string) => {
      try {
        const clear = subagentBridge()?.subagentModelClear
        if (!clear) return
        const sid = normalizeSubagentSessionID(sessionID)
        const normalizedRole = normalizeSubagentRole(role)
        void Promise.resolve()
          .then(() => clear(sid, normalizedRole))
          .then((result) => {
            if (result && typeof result === "object" && "ok" in result && !result.ok) {
              showToast(`Could not clear server subagent model file${result.error ? `: ${result.error}` : ""}`)
            }
          })
          .catch(() => {
            showToast("Could not clear server subagent model file")
          })
      } catch {
        // Never break clear on mirror failure.
      }
    }

    const toRoleEntryBase = (stored: SubagentStored | undefined): SubagentRoleEntry => {
      const pin = asSubagentPin(stored)
      if (pin) return { global: { ...pin } }
      const entry = asSubagentRoleEntry(stored)
      if (entry) return { global: entry.global ? { ...entry.global } : undefined, roles: { ...(entry.roles ?? {}) } }
      return {}
    }

    // Tombstone-free delete: an entry with no global + no roles is removed
    // from the sessions map (absent ≡ inherit) instead of writing null.
    // Rebuilds the map without the key (the 3-arg setter rejects undefined
    // under strict TS), so JSON stays clean too.
    const deleteSubagentSession = (sid: string) => {
      if (!subagentSaved.sessions || !(sid in subagentSaved.sessions)) return
      const next = { ...subagentSaved.sessions }
      delete next[sid]
      setSubagentSaved("sessions", reconcile(next))
    }

    const writeSubagentModel = (value: SubagentModelKey | undefined, sessionID?: string, role?: string) => {
      const sid = normalizeSubagentSessionID(sessionID)
      const normalizedRole = normalizeSubagentRole(role)
      const pin = value ? { providerID: value.providerID, modelID: value.modelID } : undefined
      if (sid) {
        if (!subagentSaved.sessions) setSubagentSaved("sessions", {})
        const prev = subagentSaved.sessions?.[sid]
        if (normalizedRole) {
          const base = toRoleEntryBase(prev)
          if (pin) {
            base.roles = { ...(base.roles ?? {}), [normalizedRole]: pin }
            setSubagentSaved("sessions", sid, reconcile(toStoredShape(base.global, base.roles) ?? null))
            mirrorSubagentSave(pin, sid, normalizedRole)
          } else {
            if (base.roles) delete base.roles[normalizedRole]
            if (base.roles && Object.keys(base.roles).length === 0) delete base.roles
            const next = toStoredShape(base.global, base.roles)
            if (next) setSubagentSaved("sessions", sid, reconcile(next))
            else deleteSubagentSession(sid)
            mirrorSubagentClear(sid, normalizedRole)
          }
          return
        }
        if (pin) {
          const prevEntry = asSubagentRoleEntry(prev)
          const keepRoles = prevEntry?.roles && Object.keys(prevEntry.roles).length > 0 ? prevEntry.roles : undefined
          setSubagentSaved("sessions", sid, reconcile(toStoredShape(pin, keepRoles) ?? null))
          mirrorSubagentSave(pin, sid)
        } else {
          const prevEntry = asSubagentRoleEntry(prev)
          if (prevEntry?.roles && Object.keys(prevEntry.roles).length > 0) {
            const next: SubagentRoleEntry = { roles: { ...prevEntry.roles } }
            setSubagentSaved("sessions", sid, reconcile(next))
          } else {
            deleteSubagentSession(sid)
          }
          mirrorSubagentClear(sid)
        }
        return
      }
      const prev = subagentSaved.default
      if (normalizedRole) {
        const base = toRoleEntryBase(prev)
        if (pin) {
          base.roles = { ...(base.roles ?? {}), [normalizedRole]: pin }
        } else {
          if (base.roles) delete base.roles[normalizedRole]
          if (base.roles && Object.keys(base.roles).length === 0) delete base.roles
        }
        const next = toStoredShape(base.global, base.roles)
        // Empty (no global + no roles) deletes the key instead of a null tombstone.
        setSubagentSaved("default", reconcile(next ?? undefined))
        // Legacy `model` always mirrors the global pin (TUI shape).
        setSubagentSaved("model", base.global ? { ...base.global } : undefined)
        if (pin) mirrorSubagentSave(pin, undefined, normalizedRole)
        else mirrorSubagentClear(undefined, normalizedRole)
        return
      }
      if (pin) {
        const prevEntry = asSubagentRoleEntry(prev)
        const keepRoles = prevEntry?.roles && Object.keys(prevEntry.roles).length > 0 ? prevEntry.roles : undefined
        setSubagentSaved("default", reconcile(toStoredShape(pin, keepRoles) ?? null))
        setSubagentSaved("model", pin)
        mirrorSubagentSave(pin)
      } else {
        const prevEntry = asSubagentRoleEntry(prev)
        if (prevEntry?.roles && Object.keys(prevEntry.roles).length > 0) {
          const next: SubagentRoleEntry = { roles: { ...prevEntry.roles } }
          setSubagentSaved("default", reconcile(next))
        } else {
          setSubagentSaved("default", undefined)
        }
        setSubagentSaved("model", undefined)
        mirrorSubagentClear()
      }
    }

    const readSubagentPin = (sessionID?: string, role?: string): SubagentModelKey | undefined => {
      const sid = normalizeSubagentSessionID(sessionID) ?? normalizeSubagentSessionID(id())
      if (sid) {
        const pin = resolveStoredPin(subagentSaved.sessions?.[sid], role)
        if (pin && validSubagentModel(pin)) {
          return { providerID: pin.providerID, modelID: pin.modelID }
        }
        // A session-level null/empty falls through to default (inherit).
      }
      const defPin = resolveStoredPin(subagentSaved.default, role)
      if (defPin && validSubagentModel(defPin)) {
        return { providerID: defPin.providerID, modelID: defPin.modelID }
      }
      const legacy = subagentSaved.model
      if (legacy && validSubagentModel(legacy)) {
        return { providerID: legacy.providerID, modelID: legacy.modelID }
      }
      return undefined
    }

    const subagentCurrent = (sessionID?: string, role?: string): SubagentModelKey | undefined => {
      return readSubagentPin(sessionID, role)
    }

    const subagentParsed = (sessionID?: string, role?: string) => {
      const value = subagentCurrent(sessionID, role)
      if (!value) {
        return {
          provider: "primary",
          model: "inherit",
          reasoning: false,
        }
      }
      const provider = providers.all().get(value.providerID)
      const info = provider?.models[value.modelID]
      return {
        provider: provider?.name ?? value.providerID,
        model: info?.name ?? value.modelID,
        reasoning: info?.capabilities?.reasoning ?? false,
      }
    }

    const explicitRoleCount = (sessionID?: string): number => {
      const sid = normalizeSubagentSessionID(sessionID) ?? normalizeSubagentSessionID(id())
      const seen = new Set<string>()
      const collect = (stored: SubagentStored | undefined) => {
        const entry = asSubagentRoleEntry(stored)
        if (!entry?.roles) return
        for (const [role, pin] of Object.entries(entry.roles)) {
          if (!validSubagentModel(pin)) continue
          seen.add(role)
        }
      }
      collect(subagentSaved.default)
      if (sid) {
        const sessionStored = subagentSaved.sessions?.[sid]
        // A bare session pin shadows default roles (single model).
        if (asSubagentPin(sessionStored)) {
          return validSubagentModel(sessionStored as SubagentModelKey) ? 0 : seen.size
        }
        collect(sessionStored)
        // Session roles override defaults; union count is the honest badge.
      }
      return seen.size
    }

    const subagentParsedSummary = (sessionID?: string): string => {
      const roles = explicitRoleCount(sessionID)
      if (roles > 0) return `${roles} roles`
      return subagentParsed(sessionID).model
    }

    const subagentModel = {
      ready: subagentReady,
      current: subagentCurrent,
      parsed: subagentParsed,
      parsedSummary: subagentParsedSummary,
      list() {
        const items: SubagentModelKey[] = []
        for (const provider of providers.all().values()) {
          for (const [modelID, info] of Object.entries(provider.models)) {
            if (info?.status === "deprecated") continue
            items.push({ providerID: provider.id, modelID })
          }
        }
        return items
      },
      set(value: SubagentModelKey, sessionID?: string, role?: string) {
        if (!validSubagentModel(value)) {
          showToast(`Model ${value.providerID}/${value.modelID} is not valid`)
          return
        }
        writeSubagentModel(value, sessionID, role)
      },
      clear(sessionID?: string, role?: string) {
        writeSubagentModel(undefined, sessionID, role)
      },
      cycle(direction: 1 | -1, sessionID?: string) {
        const sid = normalizeSubagentSessionID(sessionID)
        const items = subagentModel.list()
        if (items.length === 0) return
        const value = subagentCurrent(sid)
        if (!value) {
          const next = direction === 1 ? items[0] : items[items.length - 1]
          if (next) writeSubagentModel({ ...next }, sid)
          return
        }
        const index = items.findIndex((item) => item.providerID === value.providerID && item.modelID === value.modelID)
        if (index === -1) {
          const next = items[0]
          if (next) writeSubagentModel({ ...next }, sid)
          return
        }
        const next = items[index + direction]
        if (!next) {
          writeSubagentModel(undefined, sid)
          return
        }
        writeSubagentModel({ ...next }, sid)
      },
    }

    // Re-mirror the healed pin on boot so a missing server file is recreated
    // after restart (store has the value, file was deleted or never written).
    createEffect(() => {
      if (!subagentReady()) return
      const sid = normalizeSubagentSessionID(id())
      const mirrorStored = (stored: SubagentStored | undefined, targetSid: string | undefined) => {
        const pin = asSubagentPin(stored)
        if (pin && validSubagentModel(pin)) {
          mirrorSubagentSave({ providerID: pin.providerID, modelID: pin.modelID }, targetSid)
          return true
        }
        const entry = asSubagentRoleEntry(stored)
        if (!entry) return false
        let mirrored = false
        if (entry.global && validSubagentModel(entry.global)) {
          mirrorSubagentSave(
            { providerID: entry.global.providerID, modelID: entry.global.modelID },
            targetSid,
          )
          mirrored = true
        }
        for (const [role, rolePin] of Object.entries(entry.roles ?? {})) {
          if (!validSubagentModel(rolePin)) continue
          mirrorSubagentSave({ providerID: rolePin.providerID, modelID: rolePin.modelID }, targetSid, role)
          mirrored = true
        }
        return mirrored
      }
      mirrorStored(subagentSaved.default, undefined)
      const legacy = subagentSaved.model
      if (!subagentSaved.default && legacy && validSubagentModel(legacy)) {
        mirrorSubagentSave({ providerID: legacy.providerID, modelID: legacy.modelID })
      }
      if (sid) mirrorStored(subagentSaved.sessions?.[sid], sid)
    })

    const result = {
      slug: createMemo(() => base64Encode(sdk().directory)),
      model,
      subagentModel,
      agent,
      session: {
        ready: savedReady,
        reset() {
          setStore({ draft: undefined, promoting: undefined })
        },
        promote(dir: string, session: string, state?: State) {
          const next = clone(state ?? snapshot())
          if (!next) return
          const key = handoffKey(serverSDK().scope, dir, session)
          handoff.set(key, next)

          if (dir === sdk().directory) {
            setSaved("session", session, next)
          }

          setStore("promoting", next)
          setStore("draft", undefined)
        },
        restore(msg: { sessionID: string; agent: string; model: ModelKey }) {
          const session = id()
          if (!session) return
          if (msg.sessionID !== session) return
          if (saved.session[session] !== undefined) return
          if (handoff.has(handoffKey(serverSDK().scope, sdk().directory, session))) return

          setSaved("session", session, {
            agent: msg.agent,
            model: msg.model,
            variant: msg.model?.variant ?? null,
          })
        },
      },
    }
    return result
  },
})

export type ModelSelection = ReturnType<typeof useLocal>["model"]
export type SubagentModelSelection = ReturnType<typeof useLocal>["subagentModel"]
