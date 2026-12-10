// wave-2 owner: shell composition
//
// Moss shell mirroring the design mock: a top `.bar` (home, session tab strip,
// update pill, theme cycle, status), a `.main` grid that hosts the rail board,
// the route-driven center area and the board-mounted overlays. Boards keep the
// heavy interactive functionality; this file only composes regions and wires
// routing/state. `serverScoped` is rendered by ServerScopedProviders in app.tsx
// — it is accepted here only so the call-site contract mirrors NewAppLayout.
import {
  For,
  Suspense,
  Show,
  Switch,
  Match,
  createEffect,
  createMemo,
  createSignal,
  untrack,
  onCleanup,
  type JSX,
  ParentProps,
} from "solid-js"
import { lazy } from "solid-js"
import { useLocation } from "@solidjs/router"
import { makeEventListener } from "@solid-primitives/event-listener"
import { useTheme, type ColorScheme } from "@opencode-ai/ui/theme/context"

import { LayoutRoute, useLayout } from "@/context/layout"
import { usePlatform } from "@/context/platform"
import { useLanguage } from "@/context/language"
import { useGlobal } from "@/context/global"
import { ServerConnection, useServer } from "@/context/server"
import { useServerSync } from "@/context/server-sync"
import { tabKey, useTabs, type Tab } from "@/context/tabs"
import type { PromptSession } from "@/context/prompt"
import { normalizeSessionInfo } from "@/utils/session"
import { readSessionTabsRemovedDetail, SESSION_TABS_REMOVED_EVENT } from "@/components/titlebar-session-events"

import { MossShellStateProvider, useShellState } from "./shell-state"
import { mossBoardState } from "./route-map"
import { MossIcon } from "./icon"

const RailBoard = lazy(() => import("./boards/rail-board").then((module) => ({ default: module.RailBoard })))
const HomeBoard = lazy(() => import("./boards/home-board").then((module) => ({ default: module.HomeBoard })))
const PanelsBoard = lazy(() => import("./boards/panels").then((module) => ({ default: module.PanelsBoard })))
const OverlaysBoard = lazy(() => import("./boards/overlays").then((module) => ({ default: module.OverlaysBoard })))
const GatesBoard = lazy(() => import("./boards/gates").then((module) => ({ default: module.GatesBoard })))

// Window-chrome constants shared with the legacy titlebar so the moss bar keeps
// traffic lights (macOS) and native caption buttons (Windows) clear.
const macTrafficLightsBaseWidth = 84
const windowsControlsBaseWidth = 138
const mossBarHeight = 44

export function MossLayout(props: { children: JSX.Element; serverScoped?: JSX.Element }) {
  return (
    <MossShellStateProvider>
      <div data-moss class="app">
        <MossBar />
        <MossMain>{props.children}</MossMain>
        <Suspense>
          <OverlaysBoard />
        </Suspense>
      </div>
    </MossShellStateProvider>
  )
}

function MossMain(props: ParentProps) {
  const location = useLocation()
  const shell = useShellState()
  const board = createMemo(() => mossBoardState(location.pathname))
  const debugOverlay = createMemo(() => !!shell.debugBoard())

  return (
    <div class="main" classList={{"rail-collapsed": shell.leftCollapsed(), "side-collapsed": shell.rightCollapsed()}}> 
      <aside id="moss-rail" class="rail" data-name="rail-board">
        <Suspense>
          <RailBoard />
        </Suspense>
      </aside>
      <Switch>
        <Match when={board().name === "home" && !debugOverlay()}>
          {/* Home route renders the moss home board instead of the legacy
              children; draft/session routes keep the route content. */}
          <section class="view on" data-name="home-board">
            <Suspense>
              <HomeBoard />
            </Suspense>
          </section>
        </Match>
        <Match when={board().name === "session" && !debugOverlay()}>
          <section class="ses" id="ses" data-name="session-board">
            <Suspense>{props.children}</Suspense>
          </section>
          <aside class="side" id="side" data-name="panels">
            <Suspense>
              <PanelsBoard />
            </Suspense>
          </aside>
        </Match>
        <Match when={true}>
          {/* Full boards (home, draft): route content replaces .ses/.side while
              the rail stays visible, exactly like the mock's FULL handling. A
              debug board suppresses the route view so the gates board's own
              view can take the slot. */}
          <section class="view" classList={{ on: board().full && !debugOverlay() }}>
            <Suspense>{props.children}</Suspense>
          </section>
        </Match>
      </Switch>
      <Suspense>
        <GatesBoard />
      </Suspense>
    </div>
  )
}

function MossBar() {
  const layout = useLayout()
  const platform = usePlatform()
  const language = useLanguage()
  const theme = useTheme()
  const server = useServer()
  const global = useGlobal()
  const serverSync = useServerSync()
  const tabs = useTabs()
  const shell = useShellState()
  const location = useLocation()

  const health = () => global.servers.health[server.key]?.healthy
  const route = createMemo<LayoutRoute>(() => layout.route())

  // Tab highlight resolves through the same lineage the session route uses, so
  // opening a child session highlights the root session's tab (the legacy
  // titlebar's parent collapse).
  const sessionIdRoute = createMemo(() => {
    const current = route()
    return current.type === "session" ? current.sessionId : ""
  })
  // Tab decoration reads the route-owned cache. Resolution errors belong to
  // the session boundary, never to the global bar (persisted tabs may be gone).
  const lineage = createMemo(() => serverSync().session.lineage.peek(sessionIdRoute()))

  // Session title for the current session route, used for the new-draft flow
  // (same source the legacy titlebar reads).
  // Decoration must never suspend a router transition. A cold tab can lack
  // lineage/title data; awaiting a resource here can hold the route it decorates.
  const [session, setSession] = createSignal<ReturnType<typeof normalizeSessionInfo>>()
  createEffect(() => {
    const current = route()
    setSession(undefined)
    if (current.type !== "session") return
    const conn = global.servers.list().find(item => ServerConnection.key(item) === (current.server ?? server.key))
    if (!conn) return
    let stale = false
    onCleanup(() => { stale = true })
    void untrack(() => global.ensureServerCtx(conn).sdk.api.session.get({sessionID:current.sessionId}))
      .then(normalizeSessionInfo)
      .then(value => { if (!stale) setSession(value) })
      .catch(() => {})
  })

  createEffect(() => {
    const current = route()
    const value = session()
    if (current.type !== "session" || value?.id !== current.sessionId) return
    tabs.rememberSessionInfo({type:"session",server:current.server ?? server.key,sessionId:current.sessionId},value)
  })

  const currentTab = createMemo<Tab | undefined>(() => {
    const current = route()
    if (current.type === "draft") {
      return tabs.store.find((item) => item.type === "draft" && item.draftID === current.draftID)
    }
    if (current.type !== "session") return undefined
    const currentServer = current.server ?? server.key
    const direct = tabs.store.find(
      (item) => item.type === "session" && item.server === currentServer && item.sessionId === current.sessionId,
    )
    if (direct) return direct
    const rootID = lineage()?.root.id
    if (rootID) {
      return tabs.store.find(
        (item) => item.type === "session" && item.server === currentServer && item.sessionId === rootID,
      )
    }
    const parentID = session()?.parentID
    if (parentID) {
      return tabs.store.find(
        (item) => item.type === "session" && item.server === currentServer && item.sessionId === parentID,
      )
    }
  })

  const activeTabKey = createMemo(() => {
    const tab = currentTab()
    return tab ? tabKey(tab) : undefined
  })

  createEffect(() => {
    if (!tabs.ready()) return
    const tab = currentTab()
    if (tab) tabs.remember(tab)
  })

  makeEventListener(window, SESSION_TABS_REMOVED_EVENT, (event) => {
    const detail = readSessionTabsRemovedDetail(event)
    if (!detail) return
    tabs.removeSessions(detail)
  })

  const toggleHome = () => tabs.toggleHome({ home: route().type === "home", current: currentTab() })

  const openNewDraft = () => {
    const current = route()
    const activeSession = session()
    if (current.type === "session" && activeSession) {
      const sessionTab = {
        type: "session" as const,
        server: current.server ?? server.key,
        sessionId: activeSession.id,
      }
      const model = tabs.stateValue<PromptSession>(sessionTab, "prompt")?.model.current()
      void tabs.newDraft({ server: sessionTab.server, directory: activeSession.directory }, "", model)
      return
    }

    const activeTab = currentTab()
    if (activeTab?.type === "draft") {
      const model = tabs.stateValue<PromptSession>(activeTab, "prompt")?.model.current()
      void tabs.newDraft({ server: activeTab.server, directory: activeTab.directory }, "", model)
      return
    }

    if (current.type === "home") {
      const selection = layout.home.selection()
      const conn = global.servers.list().find((item) => ServerConnection.key(item) === selection.server)
      const project = conn
        ? global
            .ensureServerCtx(conn)
            .projects.list()
            .find((item) => item.worktree === selection.directory)
        : undefined
      if (conn && project) {
        void tabs.newDraft({ server: ServerConnection.key(conn), directory: project.worktree }, "")
        return
      }
    }

    const firstProject = layout.projects.list()[0]
    if (firstProject) {
      void tabs.newDraft({ server: server.key, directory: firstProject.worktree }, "")
      return
    }

    const fallback = global.servers.list().flatMap((conn) => {
      const project = global.ensureServerCtx(conn).projects.list()[0]
      return project ? [{ server: ServerConnection.key(conn), project }] : []
    })[0]
    if (fallback) void tabs.newDraft({ server: fallback.server, directory: fallback.project.worktree }, "")
  }

  // Updater states exposed to the pill follow the brief: ready, downloading,
  // installing; idle/up-to-date/checking/error states stay hidden.
  const updateState = createMemo(() => platform.updater?.state())
  const updateVisible = createMemo(() => {
    const state = updateState()
    return !!state && (state.status === "ready" || state.status === "downloading" || state.status === "installing")
  })
  const updateInstalling = createMemo(() => updateState()?.status === "installing")
  const updateVersion = createMemo(() => {
    const state = updateState()
    return state?.status === "ready" ? state.version : undefined
  })

  // Theme label cycles the color scheme with the same order the legacy layout uses.
  const colorSchemeOrder: ColorScheme[] = ["system", "light", "dark"]
  const schemeLabel = () => {
    const scheme = theme.colorScheme()
    const key = scheme === "system" ? "theme.scheme.system" : scheme === "light" ? "theme.scheme.light" : "theme.scheme.dark"
    return language.t(key)
  }
  const cycleScheme = () => {
    const index = colorSchemeOrder.indexOf(theme.colorScheme())
    const next = colorSchemeOrder[index === -1 ? 0 : (index + 1) % colorSchemeOrder.length] ?? "system"
    theme.setColorScheme(next)
  }

  const tabTitle = (tab: Tab) => {
    const title = tabs.info[tabKey(tab)]?.title
    if (title) return title
    if (tab.type === "draft") return language.t("command.session.new")
    return tab.sessionId
  }

  const gotoTab = (tab: Tab, element: HTMLElement) => {
    tabs.select(tab)
    element.scrollIntoView({ behavior: "instant" })
  }

  // Window chrome handling mirrors the legacy titlebar.
  const mac = createMemo(() => platform.platform === "desktop" && platform.os === "macos")
  const windows = createMemo(() => platform.platform === "desktop" && platform.os === "windows")
  const macTrafficLights = createMemo(() => mac() && !platform.windowFullscreen?.())
  const zoom = () => platform.webviewZoom?.() ?? 1
  const minHeight = () => (mac() ? `${mossBarHeight / zoom()}px` : undefined)
  const windowsControlsWidth = () => `${windowsControlsBaseWidth / Math.max(zoom(), 1)}px`

  return (
    <header
      class="bar"
      data-tauri-drag-region
      style={{
        "min-height": minHeight(),
        "padding-left": macTrafficLights() ? `${macTrafficLightsBaseWidth / zoom()}px` : undefined,
        width: windows() ? `env(titlebar-area-width, calc(100vw - ${windowsControlsWidth()}))` : undefined,
        "max-width": windows() ? `env(titlebar-area-width, calc(100vw - ${windowsControlsWidth()}))` : undefined,
        "margin-right": windows() ? "auto" : undefined,
      }}
    >
      <button type="button" class="b hm" aria-label={language.t("home.title")} onClick={toggleHome}>
        <MossIcon name="layers" />
        <span>{language.t("home.title")}</span>
      </button>
      <button type="button" class="b panel-toggle" aria-controls="moss-rail" aria-expanded={!shell.leftCollapsed()} aria-label={language.t(shell.leftCollapsed() ? "moss.shell.expandLeft" : "moss.shell.collapseLeft")} onClick={shell.toggleLeft}><MossIcon name="panelLeft" /></button>
      <nav class="tabs" aria-label={language.t("moss.shell.sessions")}>
        <For each={tabs.store}>
          {(tab, index) => (
            <div class="tab" classList={{ on: activeTabKey() === tabKey(tab) }}>
              <button type="button" class="tab-select" title={tabTitle(tab)} aria-current={activeTabKey() === tabKey(tab) ? "page" : undefined} onClick={event => gotoTab(tab, event.currentTarget)}>
                <span class="tab-title">{tabTitle(tab)}</span>
              </button>
              <button type="button" class="tab-close" aria-label={language.t("moss.shell.closeTab", { title: tabTitle(tab) })} onClick={event => { event.stopPropagation(); tabs.closeTab(index()) }}><MossIcon name="x" /></button>
            </div>
          )}
        </For>
        <button type="button" class="b" aria-label={language.t("command.session.new")} onClick={openNewDraft}>
          <MossIcon name="plus" />
        </button>
      </nav>
      <button type="button" class="b panel-toggle" aria-controls="side" aria-expanded={!shell.rightCollapsed()} aria-label={language.t(shell.rightCollapsed() ? "moss.shell.expandRight" : "moss.shell.collapseRight")} onClick={shell.toggleRight}><MossIcon name="panelRight" /></button>
      <Show when={updateVisible()}>
        <button
          type="button"
          class="chip p-mod"
          onClick={() => void platform.updater?.install()}
          disabled={updateInstalling()}
          aria-busy={updateInstalling()}
          aria-label={language.t("toast.update.action.installRestart")}
          title={updateVersion() ? language.t("titlebar.updateVersion", { version: updateVersion() ?? "" }) : undefined}
        >
          {language.t("titlebar.update")}
        </button>
      </Show>
      <button type="button" class="b" aria-label={language.t("moss.shell.theme")} title={schemeLabel()} onClick={cycleScheme}>
        {language.t("moss.shell.theme")}
      </button>
      <button type="button" class="b" aria-label={language.t("moss.shell.status")} onClick={shell.toggleStatus}>
        <span class="dot" classList={{ "s-run": health() === true, "s-idle": health() === undefined }} style={health() === false ? { background: "var(--bad)" } : undefined} aria-hidden="true"></span>
        <span>{language.t("moss.shell.status")}</span>
      </button>
      <Show when={import.meta.env.DEV}>
        <MossDebugNavpill
          onOpenSession={() => {
            const sessionTab = tabs.store.find((item) => item.type === "session")
            if (sessionTab) tabs.select(sessionTab)
            else openNewDraft()
          }}
          onNewDraft={openNewDraft}
          onToggleHome={toggleHome}
        />
      </Show>
    </header>
  )
}

function MossDebugNavpill(props: { onOpenSession: () => void; onNewDraft: () => void; onToggleHome: () => void }) {
  const language = useLanguage()
  const shell = useShellState()
  const location = useLocation()
  const board = createMemo(() => mossBoardState(location.pathname))

  const isSessionArea = () => board().name === "session" && !shell.debugBoard()
  const isFullArea = () => board().full && !shell.debugBoard()

  const pills: { id: string; label: string; on: () => boolean; run: () => void }[] = [
    {
      id: "splash",
      label: language.t("moss.debug.pill.splash"),
      on: () => shell.debugBoard() === "splash",
      run: () => shell.setDebugBoard(shell.debugBoard() === "splash" ? null : "splash"),
    },
    {
      id: "gate",
      label: language.t("moss.debug.pill.gate"),
      on: () => shell.debugBoard() === "gate",
      run: () => shell.setDebugBoard(shell.debugBoard() === "gate" ? null : "gate"),
    },
    {
      id: "start",
      label: language.t("moss.debug.pill.start"),
      on: () => shell.debugBoard() === "start",
      run: () => shell.setDebugBoard(shell.debugBoard() === "start" ? null : "start"),
    },
    {
      id: "session",
      label: language.t("moss.debug.pill.session"),
      on: () => isSessionArea() && shell.sidePanel() === "review" && !shell.debugDocks(),
      run: props.onOpenSession,
    },
    {
      id: "docks",
      label: language.t("moss.debug.pill.docks"),
      on: () => shell.debugDocks(),
      run: shell.toggleDebugDocks,
    },
    {
      id: "context",
      label: language.t("moss.debug.pill.context"),
      on: () => isSessionArea() && shell.sidePanel() === "context",
      run: () => shell.setSidePanel("context"),
    },
    {
      id: "review",
      label: language.t("moss.debug.pill.review"),
      on: () => isSessionArea() && shell.sidePanel() === "review",
      run: () => shell.setSidePanel("review"),
    },
    {
      id: "home",
      label: language.t("moss.debug.pill.home"),
      on: () => board().name === "home" && isFullArea(),
      run: () => {
        if (board().name === "home") {
          shell.setDebugBoard(null)
          return
        }
        props.onToggleHome()
      },
    },
    {
      id: "draft",
      label: language.t("moss.debug.pill.draft"),
      on: () => board().name === "draft" && isFullArea(),
      run: () => {
        if (board().name === "draft") return
        props.onNewDraft()
      },
    },
    {
      id: "palette",
      label: language.t("moss.debug.pill.palette"),
      on: () => shell.paletteOpen(),
      run: shell.togglePalette,
    },
    {
      id: "settings",
      label: language.t("moss.debug.pill.settings"),
      on: () => shell.settingsOpen(),
      run: shell.toggleSettings,
    },
    {
      id: "status",
      label: language.t("moss.debug.pill.status"),
      on: () => shell.statusOpen(),
      run: shell.toggleStatus,
    },
  ]

  return (
    <nav class="navpill" aria-label={language.t("moss.debug.navpill")} data-name="moss-debug">
      <div class="seg">
        <For each={pills}>
          {(pill) => (
            <button type="button" classList={{ on: pill.on() }} onClick={pill.run}>
              {pill.label}
            </button>
          )}
        </For>
        <span
          style={{
            "align-self": "center",
            font: "12px var(--m)",
            color: "var(--mute)",
            padding: "0 10px",
            "white-space": "nowrap",
          }}
        >
          {language.t("moss.debug.label")}
        </span>
      </div>
    </nav>
  )
}
