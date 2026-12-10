import { createStore } from "solid-js/store"
import { createSimpleContext } from "./helper"
import { batch, createEffect, createMemo } from "solid-js"
import { useSync } from "./sync"
import { useEvent } from "./event"
import path from "path"
import { useTuiPaths } from "./runtime"
import { useArgs } from "./args"
import { useSDK } from "./sdk"
import { RGBA } from "@opentui/core"
import { readJson, writeJsonAtomic } from "../util/persistence"
import { useTheme } from "./theme"
import { useToast } from "../ui/toast"
import { useRoute } from "./route"
import { usePermission } from "./permission"

export type LocalTheme = {
  secondary: RGBA
  accent: RGBA
  success: RGBA
  warning: RGBA
  primary: RGBA
  error: RGBA
  info: RGBA
}

export function parseModel(model: string) {
  const [providerID, ...rest] = model.split("/")
  return {
    providerID: providerID,
    modelID: rest.join("/"),
  }
}

export function recentModels(
  model: { providerID: string; modelID: string },
  recent: { providerID: string; modelID: string }[],
) {
  const seen = new Set<string>()
  return [model, ...recent]
    .filter((item) => {
      const key = `${item.providerID}/${item.modelID}`
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
    .slice(0, 10)
    .map((item) => ({ providerID: item.providerID, modelID: item.modelID }))
}

export type SubagentPin = { providerID: string; modelID: string }

/** Frozen per-role suggestion order for the UI. The role set itself is OPEN. */
export const SUBAGENT_ROLES = ["researcher", "consultant", "implementer", "reviewer", "explore", "general"] as const
export type SubagentRole = (typeof SUBAGENT_ROLES)[number]
/** Dialog scope: a concrete role, or "all" for the global fallback pin. */
export type SubagentRoleScope = string
/** Open role-key pattern (frozen): any non-empty lowercase [a-z0-9_-]{1,32}. */
const SUBAGENT_ROLE_PATTERN = /^[a-z0-9_-]{1,32}$/

function isPinShape(value: unknown): value is SubagentPin {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false
  const rec = value as Record<string, unknown>
  return (
    typeof rec.providerID === "string" &&
    rec.providerID.trim().length > 0 &&
    typeof rec.modelID === "string" &&
    rec.modelID.trim().length > 0
  )
}

export function normalizeSubagentRole(value: unknown): string | undefined {
  if (typeof value !== "string") return undefined
  const lower = value.trim().toLowerCase()
  // Open set: any valid role key is preserved (unknown keys are kept, not stripped).
  return SUBAGENT_ROLE_PATTERN.test(lower) ? lower : undefined
}

export const { use: useLocal, provider: LocalProvider } = createSimpleContext({
  name: "Local",
  init: () => {
    const sync = useSync()
    const sdk = useSDK()
    const toast = useToast()
    const theme = useTheme().theme
    const route = useRoute()
    const paths = useTuiPaths()
    const args = useArgs()
    const event = useEvent()
    const permission = usePermission()

    function isModelValid(model: { providerID: string; modelID: string }) {
      const provider = sync.data.provider.find((item) => item.id === model.providerID)
      return !!provider?.models[model.modelID]
    }

    function getFirstValidModel(...modelFns: (() => { providerID: string; modelID: string } | undefined)[]) {
      for (const modelFn of modelFns) {
        const model = modelFn()
        if (!model) continue
        if (isModelValid(model)) return model
      }
    }

    function createAgent() {
      const agents = createMemo(() => sync.data.agent.filter((agent) => agent.mode !== "subagent" && !agent.hidden))
      const visibleAgents = createMemo(() => sync.data.agent.filter((agent) => !agent.hidden))
      const [agentStore, setAgentStore] = createStore({
        current: undefined as string | undefined,
      })
      const colors = createMemo(() => [
        theme.secondary,
        theme.accent,
        theme.success,
        theme.warning,
        theme.primary,
        theme.error,
        theme.info,
      ])
      return {
        list() {
          return agents()
        },
        current() {
          return agents().find((x) => x.name === agentStore.current) ?? agents().at(0)
        },
        set(name: string) {
          if (!agents().some((x) => x.name === name))
            return toast.show({
              variant: "warning",
              message: `Agent not found: ${name}`,
              duration: 3000,
            })
          setAgentStore("current", name)
        },
        move(direction: 1 | -1) {
          batch(() => {
            const current = this.current()
            if (!current) return
            let next = agents().findIndex((x) => x.name === current.name) + direction
            if (next < 0) next = agents().length - 1
            if (next >= agents().length) next = 0
            const value = agents()[next]
            setAgentStore("current", value.name)
          })
        },
        color(name: string) {
          const index = visibleAgents().findIndex((x) => x.name === name)
          if (index === -1) return colors()[0]
          const agent = visibleAgents()[index]

          if (agent?.color) {
            const color = agent.color
            if (color.startsWith("#")) return RGBA.fromHex(color)
            // already validated by config, just satisfying TS here
            return theme[color as keyof typeof theme] as RGBA
          }
          return colors()[index % colors().length]
        },
      }
    }

    const agent = createAgent()

    function createModel() {
      const [modelStore, setModelStore] = createStore<{
        ready: boolean
        model: Record<
          string,
          {
            providerID: string
            modelID: string
          }
        >
        recent: {
          providerID: string
          modelID: string
        }[]
        favorite: {
          providerID: string
          modelID: string
        }[]
        variant: Record<string, string | undefined>
      }>({
        ready: false,
        model: {},
        recent: [],
        favorite: [],
        variant: {},
      })

      const filePath = path.join(paths.state, "model.json")
      const state = {
        pending: false,
      }

      function save() {
        if (!modelStore.ready) {
          state.pending = true
          return
        }
        state.pending = false
        void writeJsonAtomic(filePath, {
          recent: modelStore.recent,
          favorite: modelStore.favorite,
          variant: modelStore.variant,
        })
      }

      readJson<unknown>(filePath)
        .then((x) => {
          if (!x || typeof x !== "object") return
          const value = x as Record<string, unknown>
          if (Array.isArray(value.recent)) setModelStore("recent", value.recent)
          if (Array.isArray(value.favorite)) setModelStore("favorite", value.favorite)
          if (typeof value.variant === "object" && value.variant !== null)
            setModelStore("variant", value.variant as Record<string, string | undefined>)
        })
        .catch(() => {})
        .finally(() => {
          setModelStore("ready", true)
          if (state.pending) save()
        })

      const fallbackModel = createMemo(() => {
        if (args.model) {
          const { providerID, modelID } = parseModel(args.model)
          if (isModelValid({ providerID, modelID })) {
            return {
              providerID,
              modelID,
            }
          }
        }

        if (sync.data.config.model) {
          const { providerID, modelID } = parseModel(sync.data.config.model)
          if (isModelValid({ providerID, modelID })) {
            return {
              providerID,
              modelID,
            }
          }
        }

        for (const item of modelStore.recent) {
          if (isModelValid(item)) {
            return item
          }
        }

        const provider = sync.data.provider[0]
        if (!provider) return undefined
        const defaultModel = sync.data.provider_default[provider.id]
        const firstModel = Object.values(provider.models)[0]
        const model = defaultModel ?? firstModel?.id
        if (!model) return undefined
        return {
          providerID: provider.id,
          modelID: model,
        }
      })

      const currentModel = createMemo(() => {
        const a = agent.current()
        return (
          getFirstValidModel(
            () => a && modelStore.model[a.name],
            () => a && a.model,
            fallbackModel,
          ) ?? undefined
        )
      })

      return {
        current: currentModel,
        get ready() {
          return modelStore.ready
        },
        recent() {
          return modelStore.recent
        },
        favorite() {
          return modelStore.favorite
        },
        parsed: createMemo(() => {
          const value = currentModel()
          if (!value) {
            return {
              provider: "Connect a provider",
              model: "No provider selected",
              reasoning: false,
            }
          }
          const provider = sync.data.provider.find((item) => item.id === value.providerID)
          const info = provider?.models[value.modelID]
          return {
            provider: provider?.name ?? value.providerID,
            model: info?.name ?? value.modelID,
            reasoning: info?.capabilities?.reasoning ?? false,
          }
        }),
        cycle(direction: 1 | -1) {
          const current = currentModel()
          if (!current) return
          const recent = modelStore.recent
          const index = recent.findIndex((x) => x.providerID === current.providerID && x.modelID === current.modelID)
          if (index === -1) return
          let next = index + direction
          if (next < 0) next = recent.length - 1
          if (next >= recent.length) next = 0
          const val = recent[next]
          if (!val) return
          const a = agent.current()
          if (!a) return
          setModelStore("model", a.name, { ...val })
        },
        cycleFavorite(direction: 1 | -1) {
          const favorites = modelStore.favorite.filter((item) => isModelValid(item))
          if (!favorites.length) {
            toast.show({
              variant: "info",
              message: "Add a favorite model to use this shortcut",
              duration: 3000,
            })
            return
          }
          const current = currentModel()
          let index = -1
          if (current) {
            index = favorites.findIndex((x) => x.providerID === current.providerID && x.modelID === current.modelID)
          }
          if (index === -1) {
            index = direction === 1 ? 0 : favorites.length - 1
          } else {
            index += direction
            if (index < 0) index = favorites.length - 1
            if (index >= favorites.length) index = 0
          }
          const next = favorites[index]
          if (!next) return
          const a = agent.current()
          if (!a) return
          setModelStore("model", a.name, { ...next })
          setModelStore("recent", recentModels(next, modelStore.recent))
          save()
        },
        set(model: { providerID: string; modelID: string }, options?: { recent?: boolean }) {
          batch(() => {
            if (!isModelValid(model)) {
              toast.show({
                message: `Model ${model.providerID}/${model.modelID} is not valid`,
                variant: "warning",
                duration: 3000,
              })
              return
            }
            const a = agent.current()
            if (!a) return
            setModelStore("model", a.name, model)
            if (options?.recent) {
              setModelStore("recent", recentModels(model, modelStore.recent))
              save()
            }
          })
        },
        toggleFavorite(model: { providerID: string; modelID: string }) {
          batch(() => {
            if (!isModelValid(model)) {
              toast.show({
                message: `Model ${model.providerID}/${model.modelID} is not valid`,
                variant: "warning",
                duration: 3000,
              })
              return
            }
            const exists = modelStore.favorite.some(
              (x) => x.providerID === model.providerID && x.modelID === model.modelID,
            )
            const next = exists
              ? modelStore.favorite.filter((x) => x.providerID !== model.providerID || x.modelID !== model.modelID)
              : [model, ...modelStore.favorite]
            setModelStore(
              "favorite",
              next.map((x) => ({ providerID: x.providerID, modelID: x.modelID })),
            )
            save()
          })
        },
        variant: {
          selected() {
            const m = currentModel()
            if (!m) return undefined
            const key = `${m.providerID}/${m.modelID}`
            return modelStore.variant[key]
          },
          current() {
            const v = this.selected()
            if (!v) return undefined
            if (!this.list().includes(v)) return undefined
            return v
          },
          list() {
            const m = currentModel()
            if (!m) return []
            const provider = sync.data.provider.find((item) => item.id === m.providerID)
            const info = provider?.models[m.modelID]
            if (!info?.variants) return []
            return Object.keys(info.variants)
          },
          set(value: string | undefined) {
            const m = currentModel()
            if (!m) return
            const key = `${m.providerID}/${m.modelID}`
            setModelStore("variant", key, value ?? "default")
            save()
          },
          cycle() {
            const variants = this.list()
            if (variants.length === 0) return
            const current = this.current()
            if (!current) {
              this.set(variants[0])
              return
            }
            const index = variants.indexOf(current)
            if (index === -1 || index === variants.length - 1) {
              this.set(undefined)
              return
            }
            this.set(variants[index + 1])
          },
        },
      }
    }

    const model = createModel()

    function isValidSubagentSelection(model: { providerID: string; modelID: string } | undefined | null) {
      if (!model) return false
      if (typeof model.providerID !== "string" || typeof model.modelID !== "string") return false
      if (!model.providerID.trim() || !model.modelID.trim()) return false
      const provider = sync.data.provider.find((item) => item.id === model.providerID)
      return !!provider?.models[model.modelID]
    }

    function createSubagentModel() {
      // NOTE: TUI stays global-only — no sessionID threading. We read/write only
      // the file's top-level `default` slot (frozen shape: Pin | RoleEntry | null
      // where RoleEntry = { global?: Pin, roles?: Record<role, Pin> }, v1-compat
      // Pin means { global: Pin }). The `sessions` map (per-chat pins owned by
      // other surfaces) is preserved untouched via read-modify-write.
      const [subStore, setSubStore] = createStore<{
        ready: boolean
        global: SubagentPin | undefined
        roles: Record<string, SubagentPin>
      }>({
        ready: false,
        global: undefined,
        roles: {},
      })

      const filePath = path.join(paths.state, "subagent-model.json")
      const state = {
        pending: false,
      }
      let preservedSessions: Record<string, unknown> | undefined

      function toState(stored: unknown): { global: SubagentPin | undefined; roles: Record<string, SubagentPin> } {
        // v1 compat: bare Pin means { global: Pin }.
        if (isPinShape(stored)) {
          return { global: { providerID: stored.providerID, modelID: stored.modelID }, roles: {} }
        }
        if (!stored || typeof stored !== "object" || Array.isArray(stored))
          return { global: undefined, roles: {} }
        const rec = stored as Record<string, unknown>
        const global = isPinShape(rec.global)
          ? { providerID: rec.global.providerID, modelID: rec.global.modelID }
          : undefined
        const roles: Record<string, SubagentPin> = {}
        const rawRoles = rec.roles
        if (rawRoles && typeof rawRoles === "object" && !Array.isArray(rawRoles)) {
          for (const [key, val] of Object.entries(rawRoles as Record<string, unknown>)) {
            const role = normalizeSubagentRole(key)
            if (!role) continue
            if (!isPinShape(val)) continue
            roles[role] = { providerID: val.providerID, modelID: val.modelID }
          }
        }
        return { global, roles }
      }

      function save() {
        if (!subStore.ready) {
          state.pending = true
          return
        }
        state.pending = false
        const roleEntries = Object.entries(subStore.roles)
        let def: unknown = null
        if (subStore.global && roleEntries.length === 0) {
          // Single global pin: write bare-Pin default so v1 readers keep working.
          def = { ...subStore.global }
        } else if (subStore.global || roleEntries.length > 0) {
          const entry: { global?: SubagentPin; roles?: Record<string, SubagentPin> } = {}
          if (subStore.global) entry.global = { ...subStore.global }
          if (roleEntries.length > 0) {
            entry.roles = Object.fromEntries(roleEntries.map(([key, val]) => [key, { ...val }]))
          }
          def = entry
        }
        void writeJsonAtomic(filePath, {
          version: 2,
          // Empty entry (no global + no roles) omits `default` instead of a
          // null tombstone; absent ≡ inherit and keeps the file tombstone-free.
          ...(def !== null ? { default: def } : {}),
          // Legacy compat: mirror the global pin at `model` for old readers.
          ...(subStore.global ? { model: { ...subStore.global } } : {}),
          ...(preservedSessions ? { sessions: preservedSessions } : {}),
        })
      }

      readJson<unknown>(filePath)
        .then((x) => {
          if (!x || typeof x !== "object") return
          const obj = x as Record<string, unknown>
          if (obj.sessions && typeof obj.sessions === "object" && !Array.isArray(obj.sessions)) {
            // Passthrough (other surfaces own per-chat pins): preserve unknown
            // keys verbatim, drop empty (null/undefined) tombstones, cap at 500
            // like App/IPC so the map cannot grow without bound.
            const kept: Record<string, unknown> = {}
            for (const [key, entry] of Object.entries(obj.sessions as Record<string, unknown>)) {
              if (entry === null || entry === undefined) continue
              kept[key] = entry
              if (Object.keys(kept).length >= 500) break
            }
            preservedSessions = Object.keys(kept).length > 0 ? kept : undefined
          }
          const stored =
            "default" in obj ? obj.default : obj.model !== undefined ? obj.model : isPinShape(obj) ? obj : undefined
          const next = toState(stored)
          batch(() => {
            setSubStore("global", next.global)
            setSubStore("roles", next.roles)
          })
        })
        .catch(() => {})
        .finally(() => {
          setSubStore("ready", true)
          if (state.pending) save()
        })

      function validPin(pin: SubagentPin | undefined): SubagentPin | undefined {
        if (!pin) return undefined
        if (!isValidSubagentSelection(pin)) return undefined
        return { providerID: pin.providerID, modelID: pin.modelID }
      }

      function current(role?: string): SubagentPin | undefined {
        if (role !== undefined) {
          const normalized = normalizeSubagentRole(role)
          if (!normalized) return undefined
          // Role falls back to the global pin like the server (role ?? global).
          return validPin(subStore.roles[normalized]) ?? validPin(subStore.global)
        }
        return validPin(subStore.global)
      }

      function parsed(role?: string) {
        const value = current(role)
        if (!value) {
          return {
            provider: "primary",
            model: "inherit",
            reasoning: false,
          }
        }
        const provider = sync.data.provider.find((item) => item.id === value.providerID)
        const info = provider?.models[value.modelID]
        return {
          provider: provider?.name ?? value.providerID,
          model: info?.name ?? value.modelID,
          reasoning: info?.capabilities?.reasoning ?? false,
        }
      }

      function parsedSummary(): string {
        const count = SUBAGENT_ROLES.filter((role) => validPin(subStore.roles[role])).length
        if (count > 0) return `${count} roles`
        const value = validPin(subStore.global)
        if (!value) return "inherit"
        const provider = sync.data.provider.find((item) => item.id === value.providerID)
        const info = provider?.models[value.modelID]
        return info?.name ?? value.modelID
      }

      return {
        get ready() {
          return subStore.ready
        },
        current,
        parsed,
        parsedSummary,
        roles(): { role: SubagentRole; pin: SubagentPin | undefined }[] {
          return SUBAGENT_ROLES.map((role) => ({ role, pin: validPin(subStore.roles[role]) }))
        },
        list() {
          const items: { providerID: string; modelID: string }[] = []
          for (const provider of sync.data.provider) {
            for (const [modelID, info] of Object.entries(provider.models)) {
              if (info?.status === "deprecated") continue
              items.push({ providerID: provider.id, modelID })
            }
          }
          return items
        },
        set(model: { providerID: string; modelID: string }, role?: string) {
          if (!isValidSubagentSelection(model)) {
            toast.show({
              message: `Model ${model?.providerID}/${model?.modelID} is not valid`,
              variant: "warning",
              duration: 3000,
            })
            return
          }
          const pin = { providerID: model.providerID, modelID: model.modelID }
          if (role === undefined || role === "all") {
            // Global scope (also mirrored to legacy `model` on save for compat).
            setSubStore("global", pin)
          } else {
            const normalized = normalizeSubagentRole(role)
            if (!normalized) {
              toast.show({
                message: `Unknown subagent role: ${role}`,
                variant: "warning",
                duration: 3000,
              })
              return
            }
            setSubStore("roles", normalized, pin)
          }
          save()
        },
        clear(role?: string) {
          if (role === undefined || role === "all") {
            setSubStore("global", undefined)
          } else {
            const normalized = normalizeSubagentRole(role)
            if (!normalized) return
            setSubStore("roles", (prev) => {
              if (!(normalized in prev)) return prev
              const next = { ...prev }
              delete next[normalized]
              return next
            })
          }
          save()
        },
        cycle(direction: 1 | -1) {
          const items = this.list()
          if (items.length === 0) return
          const value = current()
          if (!value) {
            const next = direction === 1 ? items[0] : items[items.length - 1]
            if (!next) return
            setSubStore("global", { ...next })
            save()
            return
          }
          const index = items.findIndex((x) => x.providerID === value.providerID && x.modelID === value.modelID)
          if (index === -1) {
            const next = items[0]
            if (!next) return
            setSubStore("global", { ...next })
            save()
            return
          }
          const nextIndex = index + direction
          if (nextIndex < 0 || nextIndex >= items.length) {
            setSubStore("global", undefined)
            save()
            return
          }
          const next = items[nextIndex]
          if (!next) return
          setSubStore("global", { ...next })
          save()
        },
      }
    }

    const subagentModel = createSubagentModel()

    function createSession() {
      const [sessionStore, setSessionStore] = createStore<{
        ready: boolean
        pinned: string[]
      }>({
        ready: false,
        pinned: [],
      })

      const filePath = path.join(paths.state, "session.json")
      const state = {
        pending: false,
      }

      function save() {
        if (!sessionStore.ready) {
          state.pending = true
          return
        }
        state.pending = false
        void writeJsonAtomic(filePath, {
          pinned: sessionStore.pinned,
        })
      }

      readJson<unknown>(filePath)
        .then((x) => {
          if (!x || typeof x !== "object") return
          const pinned = (x as Record<string, unknown>).pinned
          if (Array.isArray(pinned))
            setSessionStore(
              "pinned",
              pinned.filter((item): item is string => typeof item === "string"),
            )
        })
        .catch(() => {})
        .finally(() => {
          setSessionStore("ready", true)
          if (state.pending) save()
        })

      const slots = createMemo(() => {
        const existing = new Set(sync.data.session.filter((x) => x.parentID === undefined).map((x) => x.id))
        return sessionStore.pinned.filter((id) => existing.has(id)).slice(0, 9)
      })

      function prune(sessionID: string) {
        batch(() => {
          if (sessionStore.pinned.includes(sessionID)) {
            setSessionStore(
              "pinned",
              sessionStore.pinned.filter((x) => x !== sessionID),
            )
          }
          save()
        })
      }

      event.on("session.deleted", (evt) => {
        prune(evt.properties.info.id)
      })

      return {
        get ready() {
          return sessionStore.ready
        },
        pinned() {
          return sessionStore.pinned
        },
        slots,
        isPinned(sessionID: string) {
          return sessionStore.pinned.includes(sessionID)
        },
        togglePin(sessionID: string) {
          batch(() => {
            const exists = sessionStore.pinned.includes(sessionID)
            const next = exists
              ? sessionStore.pinned.filter((x) => x !== sessionID)
              : [...sessionStore.pinned, sessionID]
            setSessionStore("pinned", next)
            save()
          })
        },
        quickSwitch(slot: number) {
          const target = slots()[slot - 1]
          if (!target) return
          if (route.data.type === "session" && route.data.sessionID === target) return
          route.navigate({ type: "session", sessionID: target })
        },
      }
    }

    const session = createSession()

    const mcp = {
      isEnabled(name: string) {
        const status = sync.data.mcp[name]
        return status?.status === "connected"
      },
      async toggle(name: string) {
        const status = sync.data.mcp[name]
        if (status?.status === "connected") {
          // Disable: disconnect the MCP
          await sdk.client.mcp.disconnect({ name })
        } else {
          // Enable/Retry: connect the MCP (handles disabled, failed, and other states)
          await sdk.client.mcp.connect({ name })
        }
      },
    }

    createEffect(() => {
      const value = agent.current()
      if (!value?.model) return
      if (isModelValid(value.model)) return
      toast.show({
        variant: "warning",
        message: `Agent ${value.name}'s configured model ${value.model.providerID}/${value.model.modelID} is not valid`,
        duration: 3000,
      })
    })

    const result = {
      model,
      agent,
      mcp,
      session,
      permission,
      subagentModel,
    }
    return result
  },
})
