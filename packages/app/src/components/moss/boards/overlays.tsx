// wave-2 owner: overlays — full-screen command palette (.ovl > .palette),
// settings sheet (.setovl > .sdlg) and status popover (.pop), fed ONLY by real
// stores: the command registry, the persisted settings store, the theme scheme
// context and the server-SDK MCP/LSP/plugin queries. The settings sheet reads
// the same store the real settings UI reads — no duplicated state.
// Real-data omissions (no simulation): palette FILES group (no file/provider
// search context exists at shell root), "Followup mode" row (settings clamps
// queue→steer upstream, so a queue/steer control would be a dead control),
// MCP/LSP/plugin sections when no directory is open (they need a location) and
// the plugin section on the v2 protocol (upstream gates it to v1 too).
import {
  For,
  Match,
  Show,
  Switch,
  createEffect,
  createMemo,
  createResource,
  onCleanup,
  type JSX,
} from "solid-js"
import { createStore } from "solid-js/store"
import { getFilename } from "@opencode-ai/core/util/path"
import type { McpServer } from "@opencode-ai/client/promise"
import { useTheme, type ColorScheme } from "@opencode-ai/ui/theme/context"

import { commandPaletteOptions, formatKeybind, type CommandOption, useCommand } from "@/context/command"
import { useGlobal } from "@/context/global"
import { useLanguage } from "@/context/language"
import { useLayout } from "@/context/layout"
import { usePlatform } from "@/context/platform"
import { ServerConnection, serverName, useServer } from "@/context/server"
import { useServerSDK } from "@/context/server-sdk"
import { useServerSync } from "@/context/server-sync"
import { tabKey, useTabs } from "@/context/tabs"
import { toggleMcp } from "@/context/global-sync/mcp"
import { useSettings } from "@/context/settings"
import { showToast } from "@/utils/toast"
import { createShellOptions, createShellSettingsController } from "@/components/settings-v2/general-controllers"
import { SettingsProvidersV2 } from "@/components/settings-v2/providers"

import { mapMcpStatus } from "../data"
import { useShellState } from "../shell-state"

export function OverlaysBoard() {
  return (
    <>
      <PaletteOverlay />
      <SettingsOverlay />
      <StatusPop />
    </>
  )
}

// ── Command palette ────────────────────────────────────────────────────────

type PaletteRow =
  | { kind: "command"; option: CommandOption }
  | {
      kind: "session"
      key: string
      tab: Extract<Parameters<ReturnType<typeof useTabs>["select"]>[0], { type: "session" }>
      title: string
      directory?: string
    }

function PaletteOverlay() {
  const shell = useShellState()
  const language = useLanguage()
  const command = useCommand()
  const tabs = useTabs()

  const [store, setStore] = createStore({
    query: "",
    active: 0,
  })

  const commandGroups = createMemo(() => {
    const query = store.query.trim().toLowerCase()
    const filtered = commandPaletteOptions(command.options).filter((option) => {
      if (!query) return true
      return [option.title, option.description, option.category].some((text) => text?.toLowerCase().includes(query))
    })
    const groups = new Map<string, CommandOption[]>()
    for (const option of filtered) {
      const category = option.category ?? language.t("palette.group.commands")
      groups.set(category, [...(groups.get(category) ?? []), option])
    }
    return groups
  })

  const sessionRows = createMemo(() => {
    const query = store.query.trim().toLowerCase()
    return tabs.store.flatMap((tab) => {
      if (tab.type !== "session") return []
      const key = tabKey(tab)
      const info = tabs.info[key]
      const title = info?.title || tab.sessionId
      if (query && !title.toLowerCase().includes(query)) return []
      return [{ key, tab, title, directory: info?.directory }]
    })
  })

  const rows = createMemo<PaletteRow[]>(() => {
    const commands: PaletteRow[] = [...commandGroups().values()].flatMap((options) =>
      options.map((option) => ({ kind: "command", option })),
    )
    const sessions: PaletteRow[] = sessionRows().map((row) => ({
      kind: "session",
      key: row.key,
      tab: row.tab,
      title: row.title,
      directory: row.directory,
    }))
    return [...commands, ...sessions]
  })

  createEffect(() => {
    store.query
    setStore("active", 0)
  })

  // Highlight side effect follows the upstream palette (onHighlight cleanup).
  const state = { cleanup: undefined as (() => void) | void, committed: false }
  onCleanup(() => {
    if (!state.committed) state.cleanup?.()
  })

  let listRef: HTMLDivElement | undefined

  const move = (delta: -1 | 1) => {
    const count = rows().length
    if (count === 0) return
    setStore("active", (index) => (index + delta + count) % count)
    requestAnimationFrame(() => {
      listRef?.querySelector("[data-active]")?.scrollIntoView({ block: "nearest" })
    })
  }

  const commit = (row: PaletteRow | undefined) => {
    if (!row) return
    state.committed = true
    state.cleanup = undefined
    shell.closeAll()
    if (row.kind === "command") row.option.onSelect?.("palette")
    else tabs.select(row.tab)
  }

  const onHighlight = (row: PaletteRow | undefined) => {
    state.cleanup?.()
    state.cleanup = undefined
    if (row?.kind !== "command") return
    state.cleanup = row.option.onHighlight?.()
  }

  const onKeyDown = (event: KeyboardEvent) => {
    if (event.key === "ArrowDown") {
      event.preventDefault()
      move(1)
      return
    }
    if (event.key === "ArrowUp") {
      event.preventDefault()
      move(-1)
      return
    }
    if (event.key === "Enter") {
      event.preventDefault()
      commit(rows()[store.active])
    }
  }

  return (
    <Show when={shell.paletteOpen()}>
      <div class="ovl on" data-name="palette" role="presentation">
        <div class="dim" data-dim onClick={() => shell.setPaletteOpen(false)} />
        <div class="palette" classList={{ "halo-glass": import.meta.env.VITE_OPENCODE_HALO }} role="dialog" aria-label={language.t("moss.overlays.palette.title")}>
          <div class="psearch">
            <input
              aria-label={language.t("palette.search.placeholder")}
              ref={(node) => {
                queueMicrotask(() => node.focus())
              }}
              value={store.query}
              onInput={(event) => setStore("query", event.currentTarget.value)}
              onKeyDown={onKeyDown}
              placeholder={language.t("palette.search.placeholder")}
              spellcheck={false}
              autocomplete="off"
              style={{
                flex: "1",
                "min-width": "0",
                background: "none",
                border: "0",
                color: "var(--ink)",
                font: "18px var(--f)",
              }}
            />
            <span class="caret" aria-hidden="true" />
          </div>
          <div class="pbody" ref={listRef}>
            <Show
              when={rows().length > 0}
              fallback={
                <div class="mut" style={{ padding: "16px 12px", "text-align": "center" }}>
                  {language.t("palette.empty")}
                </div>
              }
            >
              <For each={[...commandGroups().entries()]}>
                {([category, options]) => (
                  <>
                    <div class="pgrp">{category}</div>
                    <For each={options}>
                      {(option) => {
                        const index = createMemo(() => rows().findIndex((row) => row.kind === "command" && row.option === option))
                        return (
                          <button
                            type="button"
                            class="prow"
                            classList={{ on: index() === store.active }}
                            data-active={index() === store.active ? "" : undefined}
                            aria-selected={index() === store.active}
                            role="option"
                            onMouseMove={(event) => {
                              if (event.movementX === 0 && event.movementY === 0) return
                              const next = index()
                              if (next !== store.active) {
                                setStore("active", next)
                                onHighlight(rows()[next])
                              }
                            }}
                            onMouseDown={(event) => event.preventDefault()}
                            onClick={() => commit(rows()[index()])}
                          >
                            <span>{option.title}</span>
                            <Show when={option.description}>
                              <span class="mut" style={{ overflow: "hidden", "text-overflow": "ellipsis", "white-space": "nowrap" }}>
                                {option.description}
                              </span>
                            </Show>
                            <span class="kbd" style={{ "margin-left": "auto", "white-space": "nowrap" }}>
                              {formatKeybind(option.keybind ?? "", language.t)}
                            </span>
                          </button>
                        )
                      }}
                    </For>
                  </>
                )}
              </For>
              <Show when={sessionRows().length > 0}>
                <div class="pgrp">{language.t("command.category.session")}</div>
                <For each={sessionRows()}>
                  {(row) => {
                    const index = createMemo(() => rows().findIndex((item) => item.kind === "session" && item.key === row.key))
                    return (
                      <button
                        type="button"
                        class="prow"
                        classList={{ on: index() === store.active }}
                        data-active={index() === store.active ? "" : undefined}
                        aria-selected={index() === store.active}
                        role="option"
                        onMouseMove={(event) => {
                          if (event.movementX === 0 && event.movementY === 0) return
                          const next = index()
                          if (next !== store.active) setStore("active", next)
                        }}
                        onMouseDown={(event) => event.preventDefault()}
                        onClick={() => commit(rows()[index()])}
                      >
                        <span>{row.title}</span>
                        <Show when={row.directory}>
                          <span class="mut" style={{ "margin-left": "auto", "font-size": "13px" }}>
                            {getFilename(row.directory ?? "")}
                          </span>
                        </Show>
                      </button>
                    )
                  }}
                </For>
              </Show>
            </Show>
          </div>
          <div class="pfoot">
            <span>{language.t("moss.overlays.palette.footerNav")}</span>
            <span>{language.t("moss.overlays.palette.footerEsc")}</span>
          </div>
        </div>
      </div>
    </Show>
  )
}

// ── Settings sheet ─────────────────────────────────────────────────────────

const Strow = (props: { title: string; description?: string; ctl: JSX.Element }) => (
  <div class="strow">
    <span class="kl">
      <b>{props.title}</b>
      <Show when={props.description}>
        <p>{props.description}</p>
      </Show>
    </span>
    <span class="ctl">{props.ctl}</span>
  </div>
)

const Sw = (props: { on: boolean; onToggle: () => void; title: string }) => (
  <button
    type="button"
    class="sw"
    classList={{ on: props.on }}
    role="switch"
    aria-checked={props.on}
    title={props.title}
    onClick={() => props.onToggle()}
  >
    <i />
  </button>
)

const ChipSelect = (props: {
  label: string
  value: string
  options: { value: string; label: string }[]
  onChange: (value: string) => void
}) => (
  <select
    aria-label={props.label}
    value={props.value}
    onChange={(event) => props.onChange(event.currentTarget.value)}
    style={{
      cursor: "pointer",
      font: "13px var(--m)",
      background: "var(--g0)",
      color: "var(--ink)",
      border: "0",
      padding: "8px 12px",
      "border-radius": "10px",
    }}
  >
    <For each={props.options}>{(option) => <option value={option.value}>{option.label}</option>}</For>
  </select>
)

function SettingsOverlay() {
  const shell = useShellState()
  const language = useLanguage()
  const platform = usePlatform()
  const settings = useSettings()
  const theme = useTheme()
  const shellCtl = createShellSettingsController()
  const layout = useLayout()
  const tabs = useTabs()
  const sync = useServerSync()
  const directory = createMemo(() => {
    const route = layout.route()
    if (route.type === "dir-new-sesssion") return route.dir
    if (route.type === "draft") {
      const tab = tabs.store.find((item) => item.type === "draft" && item.draftID === route.draftID)
      return tab?.type === "draft" ? tab.directory : undefined
    }
    if (route.type === "session") return sync().session.get(route.sessionId)?.directory
    return undefined
  })

  const [store, setStore] = createStore({ section: "general" as "general" | "appearance" | "providers" })

  const schemeOptions = createMemo<{ scheme: ColorScheme; label: string }[]>(() => [
    { scheme: "system", label: language.t("theme.scheme.system") },
    { scheme: "light", label: language.t("theme.scheme.light") },
    { scheme: "dark", label: language.t("theme.scheme.dark") },
  ])

  const languageOptions = createMemo(() =>
    language.locales.map((locale) => ({ value: locale, label: language.label(locale) })),
  )

  const shellOptions = createMemo(() =>
    createShellOptions({
      shells: shellCtl.shells(),
      current: shellCtl.current(),
    }),
  )
  const shellValue = createMemo(() => shellOptions().find((option) => option.value === shellCtl.current())?.value ?? shellOptions()[0]?.value)
  const shellOptionLabel = (option: ReturnType<typeof createShellOptions>[number]) => {
    if (option.id === "auto") return language.t("settings.general.row.shell.autoDefault")
    if (!option.terminalOnly) return option.name
    return `${option.name} (${language.t("settings.general.row.shell.terminalOnly")})`
  }

  return (
    <Show when={shell.settingsOpen()}>
      <div class="setovl on" data-name="settings">
        <div class="dim" data-dim onClick={() => shell.setSettingsOpen(false)} />
        <div class="sdlg" role="dialog" aria-label={language.t("moss.overlays.settings.title")}>
          <div class="snav">
            <div class="brand">
              opencode<i>moss</i>
            </div>
            <button
              type="button"
              class="row"
              classList={{ on: store.section === "general" }}
              onClick={() => setStore("section", "general")}
            >
              {language.t("settings.tab.general")}
            </button>
            <button
              type="button"
              class="row"
              classList={{ on: store.section === "appearance" }}
              onClick={() => setStore("section", "appearance")}
            >
              {language.t("settings.general.section.appearance")}
            </button>
            <button
              type="button"
              class="row"
              classList={{ on: store.section === "providers" }}
              onClick={() => setStore("section", "providers")}
            >
              {language.t("settings.providers.title")}
            </button>
            <div style={{ flex: 1 }} />
            <span class="mut" style={{ font: "13px var(--m)", padding: "8px" }}>
              {language.t("moss.overlays.settings.version", { version: platform.version ?? "" })}
            </span>
          </div>
          <div class="sbody">
            <Switch>
              <Match when={store.section === "providers"}>
                <SettingsProvidersV2 directory={directory} onBack={() => shell.setSettingsOpen(true)} />
              </Match>
              <Match when={store.section === "general"}>
                <h2 style={{ "font-size": "24px", "letter-spacing": "-0.02em", "margin-bottom": "6px" }}>
                  {language.t("settings.tab.general")}
                </h2>
                <Show when={settings.general.newInterfaceNoticeVisible()}>
                  <div class="showice">
                    <span class="dot" />
                    <span style={{ "font-weight": "500" }}>
                      {language.t("settings.general.row.newInterfaceNotice.title")}
                    </span>
                    <button
                      type="button"
                      class="btn q"
                      style={{ "margin-left": "auto", padding: "6px 14px" }}
                      onClick={() => settings.general.dismissNewInterfaceNotice()}
                    >
                      {language.t("settings.general.row.newInterfaceNotice.dismiss")}
                    </button>
                  </div>
                </Show>

                <Strow
                  title={language.t("settings.general.row.language.title")}
                  description={language.t("settings.general.row.language.description")}
                  ctl={
                    <ChipSelect
                      label={language.t("settings.general.row.language.title")}
                      value={language.locale()}
                      options={languageOptions()}
                      onChange={(value) => {
                        // ChipSelect emits the raw select value; resolve it
                        // against the Locale-typed option list instead of casting.
                        const locale = languageOptions().find((option) => option.value === value)?.value
                        if (locale) language.setLocale(locale)
                      }}
                    />
                  }
                />

                <Strow
                  title={language.t("moss.overlays.settings.permissions.title")}
                  description={language.t("moss.overlays.settings.permissions.description")}
                  ctl={
                    <Sw
                      on={settings.permissions.autoApprove()}
                      onToggle={() => settings.permissions.setAutoApprove(!settings.permissions.autoApprove())}
                      title={language.t("moss.overlays.settings.permissions.title")}
                    />
                  }
                />

                <Strow
                  title={language.t("settings.general.row.shell.title")}
                  description={language.t("settings.general.row.shell.description")}
                  ctl={
                    <Show when={shellValue()}>
                      <ChipSelect
                        label={language.t("settings.general.row.shell.title")}
                        value={shellValue() ?? ""}
                        options={shellOptions().map((option) => ({ value: option.value, label: shellOptionLabel(option) }))}
                        onChange={(value) => shellCtl.select(value)}
                      />
                    </Show>
                  }
                />

                <Strow
                  title={language.t("settings.general.row.reasoningSummaries.title")}
                  description={language.t("settings.general.row.reasoningSummaries.description")}
                  ctl={
                    <Sw
                      on={settings.general.showReasoningSummaries()}
                      onToggle={() => settings.general.setShowReasoningSummaries(!settings.general.showReasoningSummaries())}
                      title={language.t("settings.general.row.reasoningSummaries.title")}
                    />
                  }
                />

                <Strow
                  title={language.t("settings.general.row.shellToolPartsExpanded.title")}
                  description={language.t("settings.general.row.shellToolPartsExpanded.description")}
                  ctl={
                    <Sw
                      on={settings.general.shellToolPartsExpanded()}
                      onToggle={() => settings.general.setShellToolPartsExpanded(!settings.general.shellToolPartsExpanded())}
                      title={language.t("settings.general.row.shellToolPartsExpanded.title")}
                    />
                  }
                />

                <Strow
                  title={language.t("settings.general.row.editToolPartsExpanded.title")}
                  description={language.t("settings.general.row.editToolPartsExpanded.description")}
                  ctl={
                    <Sw
                      on={settings.general.editToolPartsExpanded()}
                      onToggle={() => settings.general.setEditToolPartsExpanded(!settings.general.editToolPartsExpanded())}
                      title={language.t("settings.general.row.editToolPartsExpanded.title")}
                    />
                  }
                />

                <Strow
                  title={language.t("settings.general.row.showFileTree.title")}
                  description={language.t("settings.general.row.showFileTree.description")}
                  ctl={
                    <Sw
                      on={settings.general.showFileTree()}
                      onToggle={() => settings.general.setShowFileTree(!settings.general.showFileTree())}
                      title={language.t("settings.general.row.showFileTree.title")}
                    />
                  }
                />

                <Show when={!import.meta.env.VITE_OPENCODE_HALO}>
                  <Strow
                    title={language.t("moss.overlays.settings.mossDesign.title")}
                    description={language.t("moss.overlays.settings.mossDesign.description")}
                    ctl={
                      <div style={{ display: "flex", "align-items": "center", gap: "10px" }}>
                        <Sw
                          on={settings.general.mossDesign()}
                          onToggle={() => settings.general.setMossDesign(!settings.general.mossDesign())}
                          title={language.t("moss.overlays.settings.mossDesign.title")}
                        />
                        <span class="pill p-ok" style={{ "font-size": "13px" }}>
                          {language.t("moss.overlays.settings.mossDesign.badge")}
                        </span>
                      </div>
                    }
                  />
                </Show>
              </Match>

              <Match when={store.section === "appearance"}>
                <h2 style={{ "font-size": "24px", "letter-spacing": "-0.02em", "margin-bottom": "6px" }}>
                  {language.t("settings.general.section.appearance")}
                </h2>
                <Strow
                  title={language.t("settings.general.row.colorScheme.title")}
                  description={language.t("settings.general.row.colorScheme.description")}
                  ctl={
                    <div class="seg">
                      <For each={schemeOptions()}>
                        {(option) => (
                          <button
                            type="button"
                            classList={{ on: theme.colorScheme() === option.scheme }}
                            onClick={() => theme.setColorScheme(option.scheme)}
                          >
                            {option.label}
                          </button>
                        )}
                      </For>
                    </div>
                  }
                />
              </Match>
            </Switch>
          </div>
        </div>
      </div>
    </Show>
  )
}

// ── Status popover ─────────────────────────────────────────────────────────

type StatusSection = "servers" | "mcp" | "lsp" | "plugins"
type McpStatusEntry = [string, McpServer["status"]]
type LspEntry = { id: string; name?: string; status: string }

function StatusPop() {
  const shell = useShellState()
  const language = useLanguage()
  const global = useGlobal()
  const server = useServer()
  const serverSDK = useServerSDK()
  const layout = useLayout()
  const tabs = useTabs()

  // Directory resolution at shell root (no directory-scoped useSync here):
  // resolve the routed tab through the tabs context metadata the session and
  // draft layouts remember (TabInfo.directory), mirroring how the shell bar
  // resolves the active tab. Sessions opened without remembered metadata leave
  // no directory — the MCP/LSP sections render the absent-data note instead of
  // guessed rows.
  const directory = createMemo(() => {
    const route = layout.route()
    if (route.type === "draft") {
      const draft = tabs.store.find((tab) => tab.type === "draft" && tab.draftID === route.draftID)
      if (draft?.type === "draft") return draft.directory
      return undefined
    }
    if (route.type !== "session") return undefined
    const sessionServer = route.server ?? server.key
    const direct = tabs.store.find(
      (tab) => tab.type === "session" && tab.server === sessionServer && tab.sessionId === route.sessionId,
    )
    const tab = direct ?? tabs.store.find((item) => item.type === "session" && item.sessionId === route.sessionId)
    return tab ? tabs.info[tabKey(tab)]?.directory : undefined
  })

  const [status, statusActions] = createResource(
    () => {
      const dir = directory()
      if (!dir) return undefined
      return { dir }
    },
    async (input): Promise<{ mcp: McpStatusEntry[]; lsp: LspEntry[]; plugins: string[] }> => {
      const sdk = serverSDK()
      const proto = await sdk.protocol
      if (proto === "v1") {
        const legacy = sdk.createClient({ directory: input.dir, throwOnError: true })
        const [mcp, lsp, config] = await Promise.all([
          legacy.mcp
            .status()
            .then((result) => Object.entries(result.data ?? {}) as McpStatusEntry[])
            .catch(() => [] as McpStatusEntry[]),
          legacy.lsp
            .status()
            .then((result) =>
              (result.data ?? []).map((item) => ({ id: item.id ?? "", name: item.name, status: item.status })),
            )
            .catch(() => [] as LspEntry[]),
          legacy.config
            .get()
            .then((result) => {
              const plugin = result.data?.plugin as unknown
              const list = Array.isArray(plugin) ? plugin : []
              return list.flatMap((item) => {
                if (typeof item === "string") return [item]
                if (Array.isArray(item) && typeof item[0] === "string") return [item[0]]
                return []
              })
            })
            .catch(() => [] as string[]),
        ])
        return { mcp, lsp, plugins: config }
      }
      const [mcp, lsp] = await Promise.all([
        sdk.api.mcp
          .list({ location: { directory: input.dir } })
          .then((result) => result.data.map((item) => [item.name, item.status] as McpStatusEntry))
          .catch(() => [] as McpStatusEntry[]),
        sdk
          .createClient({ directory: input.dir, throwOnError: true })
          .lsp.status()
          .then((result) =>
            (result.data ?? []).map((item) => ({ id: item.id ?? "", name: item.name, status: item.status })),
          )
          .catch(() => [] as LspEntry[]),
      ])
      return { mcp, lsp, plugins: [] }
    },
  )

  // Live MCP/LSP updates follow the upstream status popover's event-driven
  // refetch on mcp.status.changed / lsp.updated (server-sync.tsx invalidates
  // the same queries on these events).
  createEffect(() => {
    const sdk = serverSDK()
    const dir = directory()
    const refetch = () => {
      void statusActions.refetch()
    }
    const unsubs = [sdk.event.on("global", refetch)]
    if (dir) unsubs.push(sdk.event.on(dir, refetch))
    onCleanup(() => {
      unsubs.forEach((unsub) => unsub())
    })
  })

  const [store, setStore] = createStore({
    section: "mcp" as StatusSection,
    pendingMcp: undefined as string | undefined,
  })

  const sections = createMemo<StatusSection[]>(() => {
    const list: StatusSection[] = ["servers"]
    if (directory()) {
      list.push("mcp", "lsp")
      if (serverSDK().protocolKind() === "v1") list.push("plugins")
    }
    return list
  })

  const section = createMemo(() => {
    const current = sections().includes(store.section) ? store.section : "servers"
    return current
  })

  const mcpConnected = createMemo(() => (status.latest?.mcp ?? []).filter(([, value]) => value.status === "connected").length)
  const lspCount = createMemo(() => (status.latest?.lsp ?? []).length)
  const pluginsCount = createMemo(() => (status.latest?.plugins ?? []).length)

  const serverCount = createMemo(() => global.servers.list().length)

  const segLabel = (kind: StatusSection) => {
    const labels: Record<StatusSection, string> = {
      servers: language.t("status.popover.tab.servers"),
      mcp: language.t("status.popover.tab.mcp"),
      lsp: language.t("status.popover.tab.lsp"),
      plugins: language.t("status.popover.tab.plugins"),
    }
    const count =
      kind === "servers" ? serverCount() : kind === "mcp" ? mcpConnected() : kind === "lsp" ? lspCount() : pluginsCount()
    return count > 0 ? `${count} ${labels[kind]}` : labels[kind]
  }

  const toggleMcpRow = (name: string, raw: McpServer["status"]) => {
    const dir = directory()
    if (!dir || store.pendingMcp) return
    setStore("pendingMcp", name)
    const sdk = serverSDK()
    const legacy = () => sdk.createClient({ directory: dir, throwOnError: true })
    Promise.resolve(sdk.protocol)
      .then(async (proto) => {
        await toggleMcp({
          status: raw.status,
          connect: async () => {
            if (proto === "v1") await legacy().mcp.connect({ name })
            else await sdk.api.mcp.connect({ server: name, location: { directory: dir } })
          },
          disconnect: async () => {
            if (proto === "v1") await legacy().mcp.disconnect({ name })
            else await sdk.api.mcp.disconnect({ server: name, location: { directory: dir } })
          },
          authenticate: async () => {
            await legacy().mcp.auth.authenticate({ name })
          },
          refresh: async () => {
            void statusActions.refetch()
          },
        })
      })
      .catch((error) => {
        showToast({
          variant: "error",
          title: language.t("common.requestFailed"),
          description: error instanceof Error ? error.message : String(error),
        })
      })
      .finally(() => setStore("pendingMcp", undefined))
  }

  // "s-bad" is not a moss class: coral is painted by the inline var(--bad)
  // background (the mock does the same), so failed dots carry no class token.
  const mcpDot = (code: string) => {
    if (code === "connected") return "s-run"
    if (code === "needsAuth") return "s-need"
    if (code === "failed") return ""
    return "s-idle"
  }

  const mcpRight = (entry: McpStatusEntry) => {
    const mapped = mapMcpStatus(entry[0], entry[1], (key) => language.t(key))
    if (mapped.reason && mapped.code === "failed") {
      return language.t("moss.overlays.status.failedDetail", { reason: mapped.reason })
    }
    if (mapped.code === "needsAuth") return language.t("moss.overlays.status.authRow")
    return mapped.label
  }

  const serverDot = (healthy: boolean | undefined) => (healthy === true ? "s-run" : healthy === false ? "" : "s-idle")
  const lspDot = (item: LspEntry) => (item.status === "connected" ? "s-done" : item.status === "error" ? "" : "s-idle")

  return (
    <Show when={shell.statusOpen()}>
      <div class="pop on" data-name="status" role="dialog" aria-label={language.t("status.popover.ariaLabel")}>
        <div class="seg">
          <For each={sections()}>
            {(kind) => (
              <button type="button" classList={{ on: section() === kind }} onClick={() => setStore("section", kind)}>
                {segLabel(kind)}
              </button>
            )}
          </For>
        </div>

        <Switch>
          <Match when={section() === "servers"}>
            <For each={global.servers.list()}>
              {(conn) => {
                const key = ServerConnection.key(conn)
                const dot = createMemo(() => serverDot(global.servers.health[key]?.healthy))
                return (
                  <div class="row">
                    <span class={`dot ${dot()}`} style={dot() === "" ? { background: "var(--bad)" } : undefined} />
                    <b>{serverName(conn)}</b>
                    <span class="mut" style={{ "margin-left": "auto", "font-size": "13px" }}>
                      <Show when={global.servers.health[key]} fallback="—">
                        {(health) =>
                          health().healthy ? language.t("moss.overlays.status.healthy") : language.t("moss.overlays.status.unreachable")
                        }
                      </Show>
                    </span>
                  </div>
                )
              }}
            </For>
          </Match>

          <Match when={section() === "mcp"}>
            <Show
              when={status.latest}
              fallback={
                <div class="mut" style={{ padding: "10px 6px", "font-size": "13px" }}>
                  {language.t("common.loading")}
                </div>
              }
            >
              {(data) => (
                <Show
                  when={data().mcp.length > 0}
                  fallback={
                    <div class="mut" style={{ padding: "10px 6px", "font-size": "13px" }}>
                      {language.t("dialog.mcp.empty")}
                    </div>
                  }
                >
                  <For each={data().mcp}>
                    {([name, raw]) => {
                      const mapped = createMemo(() => mapMcpStatus(name, raw, (key) => language.t(key)))
                      const pending = () => store.pendingMcp === name
                      return (
                        <button
                          type="button"
                          class="row"
                          disabled={pending()}
                          aria-busy={pending()}
                          title={language.t("moss.overlays.status.toggleTitle", { name })}
                          onClick={() => toggleMcpRow(name, raw)}
                        >
                          <span class={`dot ${mcpDot(mapped().code)}`} style={mapped().code === "failed" ? { background: "var(--bad)" } : undefined} />
                          <b>{name}</b>
                          <span class="mut" style={{ "margin-left": "auto", "font-size": "13px" }}>
                            {mcpRight([name, raw])}
                          </span>
                        </button>
                      )
                    }}
                  </For>
                  <p class="mut" style={{ font: "13px var(--m)", padding: "4px 6px 2px" }}>
                    {language.t("moss.overlays.status.mcpNote")}
                  </p>
                </Show>
              )}
            </Show>
          </Match>

          <Match when={section() === "lsp"}>
            <Show
              when={status.latest}
              fallback={
                <div class="mut" style={{ padding: "10px 6px", "font-size": "13px" }}>
                  {language.t("common.loading")}
                </div>
              }
            >
              {(data) => (
                <Show
                  when={data().lsp.length > 0}
                  fallback={
                    <div class="mut" style={{ padding: "10px 6px", "font-size": "13px" }}>
                      {language.t("dialog.lsp.empty")}
                    </div>
                  }
                >
                  <For each={data().lsp}>
                    {(item) => (
                      <div class="row">
                        <span class={`dot ${lspDot(item)}`} style={item.status === "error" ? { background: "var(--bad)" } : undefined} />
                        <b>{item.name || item.id}</b>
                        <span class="mut" style={{ "margin-left": "auto", "font-size": "13px" }}>
                          {item.status === "connected" ? language.t("moss.overlays.status.lspConnected") : language.t("moss.overlays.status.lspError")}
                        </span>
                      </div>
                    )}
                  </For>
                </Show>
              )}
            </Show>
          </Match>

          <Match when={section() === "plugins"}>
            <Show
              when={status.latest}
              fallback={
                <div class="mut" style={{ padding: "10px 6px", "font-size": "13px" }}>
                  {language.t("common.loading")}
                </div>
              }
            >
              {(data) => (
                <Show
                  when={data().plugins.length > 0}
                  fallback={
                    <div class="mut" style={{ padding: "10px 6px", "font-size": "13px" }}>
                      {language.t("dialog.plugins.empty")}
                    </div>
                  }
                >
                  <For each={data().plugins}>
                    {(plugin) => (
                      <div class="row">
                        <span class="dot s-done" />
                        <b>{plugin}</b>
                      </div>
                    )}
                  </For>
                </Show>
              )}
            </Show>
          </Match>
        </Switch>

        <Show when={sections().length === 1}>
          <p class="mut" style={{ padding: "4px 6px", "font-size": "13px" }}>
            {language.t("moss.overlays.status.noDirectory")}
          </p>
          <button
            type="button"
            class="btn q"
            style={{ "align-self": "flex-end", padding: "6px 14px" }}
            onClick={() => shell.closeAll()}
          >
            {language.t("moss.overlays.status.close")}
          </button>
        </Show>
      </div>
    </Show>
  )
}
