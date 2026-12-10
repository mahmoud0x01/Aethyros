import { A, useLocation, useNavigate } from "@solidjs/router"
import { createQuery } from "@tanstack/solid-query"
import { getFilename } from "@opencode-ai/core/util/path"
import { createEffect, createMemo, For, Match, on, onCleanup, onMount, Show, Suspense, Switch, type ParentProps } from "solid-js"
import { createStore } from "solid-js/store"
import { useTheme } from "@opencode-ai/ui/theme/context"
import { useCommand, DEFAULT_PALETTE_KEYBIND, formatKeybind } from "@/context/command"
import { useGlobal } from "@/context/global"
import { useLanguage } from "@/context/language"
import { useLayout } from "@/context/layout"
import { usePlatform } from "@/context/platform"
import { ServerConnection, useServer } from "@/context/server"
import { ServerSDKProvider, useServerSDK } from "@/context/server-sdk"
import { ServerSyncProvider, useServerSync } from "@/context/server-sync"
import { useTabs } from "@/context/tabs"
import { useDirectoryPicker } from "@/components/directory-picker"
import { useProviders } from "@/hooks/use-providers"
import { getSessionContext } from "@/components/session/session-context-metrics"
import { useHomeSessionRecords } from "@/components/moss/boards/home-board"
import { OverlaysBoard } from "@/components/moss/boards/overlays"
import { PanelsBoard } from "@/components/moss/boards/panels"
import { MossShellStateProvider, useShellState } from "@/components/moss/shell-state"
import { fmtTokens } from "@/components/moss/data"
import { sessionHref } from "@/utils/session-route"
import { sessionTitle } from "@/utils/session-title"
import { HaloAurora, HaloIcon, HaloLens, HaloOrb, haloIcons } from "./material"
import "./halo.css"

const sections = ["today", "runs", "agents", "memory", "skills"] as const
type Section = (typeof sections)[number]

export function HaloLayout(props: ParentProps) {
  return <MossShellStateProvider><HaloWorkspace>{props.children}</HaloWorkspace></MossShellStateProvider>
}

function HaloWorkspace(props: ParentProps) {
  const shell = useShellState()
  const theme = useTheme()
  const language = useLanguage()
  const platform = usePlatform()
  const layout = useLayout()
  const sync = useServerSync()
  const server = useServer()
  const global = useGlobal()
  const tabs = useTabs()
  const command = useCommand()
  const location = useLocation()
  const navigate = useNavigate()
  const pickDirectory = useDirectoryPicker()
  const records = useHomeSessionRecords(() => true)
  const [view, setView] = createStore({ section: "today" as Section, rail: false, inspector: false, details: false,
    marker: { top: 0, height: 0 }, prompt: "" })
  const navButtons: Partial<Record<Section, HTMLButtonElement>> = {}
  const activeServer = createMemo(() => {
    const route = layout.route()
    const key = route.type === "home" ? server.key : route.server
    return server.list.find((connection) => ServerConnection.key(connection) === key) ?? server.current
  })
  const focusedSession = createMemo(() => {
    const route = layout.route()
    const connection = activeServer()
    if (route.type !== "session" || !connection) return undefined
    return global.ensureServerCtx(connection).sync.session.data.info[route.sessionId]
  })
  const activeID = () => {
    const route = layout.route()
    return route.type === "session" ? route.sessionId : undefined
  }
  const directory = () => {
    const route = layout.route()
    const connection = activeServer()
    const draft = route.type === "draft" ? tabs.store.find((tab) => tab.type === "draft" && tab.draftID === route.draftID) : undefined
    if (draft?.type === "draft") return draft.directory
    const project = connection ? global.ensureServerCtx(connection).projects.list()[0]?.worktree : undefined
    return focusedSession()?.directory || (route.type === "home" && layout.home.selection().directory) || project
  }
  const title = () => focusedSession()?.title && sessionTitle(focusedSession()!.title)
  const recent = () => records().slice(0, 3)
  const running = createMemo(() => records().filter((entry) => sync().session.data.session_working(entry.session.id)).length)
  const mac = () => platform.platform === "desktop" && platform.os === "macos" && !platform.windowFullscreen?.()
  const keyHint = () => formatKeybind(DEFAULT_PALETTE_KEYBIND, language.t)
  const toggleTheme = () => theme.setColorScheme(theme.mode() === "dark" ? "light" : "dark")
  const go = (section: Section) => setView({ section, rail: false })

  function newDraft(prompt = "", chooseProject = false, target = directory()) {
    const connection = activeServer()
    if (!connection) return
    const serverKey = ServerConnection.key(connection)
    if (target && !chooseProject) {
      void tabs.newDraft({ server: serverKey, directory: target }, prompt)
      setView("prompt", "")
      go("today")
      return
    }
    pickDirectory({
      server: connection,
      multiple: false,
      title: language.t("command.project.open"),
      onSelect: (result) => {
        const path = Array.isArray(result) ? result[0] : result
        if (!path) return
        layout.projects.open(path)
        void tabs.newDraft({ server: serverKey, directory: path }, prompt)
        setView("prompt", "")
        go("today")
      },
    })
  }

  command.register("halo", () => [
    { id: "command.palette", title: language.t("halo.search"), hidden: true, keybind: DEFAULT_PALETTE_KEYBIND, onSelect: shell.togglePalette },
    { id: "session.new", title: language.t("command.session.new"), keybind: "mod+n", onSelect: () => newDraft() },
    { id: "project.open", title: language.t("command.project.open"), keybind: "mod+o", onSelect: () => newDraft("", true) },
    { id: "halo.home", title: language.t("home.title"), onSelect: () => { go("today"); navigate("/") } },
    { id: "halo.close-session", title: language.t("session.error.notFound.closeTab"), disabled: !activeID(), onSelect: () => {
      const route = layout.route()
      if (route.type !== "session") return
      tabs.removeSessionTab({ sessionId: route.sessionId, server: route.server ?? server.key })
      navigate("/")
    } },
    { id: "halo.settings", title: language.t("sidebar.settings"), keybind: "mod+comma", onSelect: shell.toggleSettings },
    { id: "halo.status", title: language.t("moss.shell.status"), onSelect: shell.toggleStatus },
    { id: "halo.theme", title: language.t("halo.theme"), onSelect: toggleTheme },
    ...sections.map((section) => ({ id: `halo.${section}`, title: language.t(`halo.${section}`), onSelect: () => go(section) })),
  ])

  const measure = () => {
    const active = navButtons[view.section]
    if (active) setView("marker", { top: active.offsetTop, height: active.offsetHeight })
  }
  onMount(() => {
    if (!localStorage.getItem("opencode-color-scheme")) theme.setColorScheme("dark")
    const observer = new ResizeObserver(measure)
    Object.values(navButtons).forEach((button) => observer.observe(button))
    onCleanup(() => observer.disconnect())
  })
  createEffect(measure)
  createEffect(() => {
    location.pathname
    go("today")
    setView("details", false)
  })

  const isHome = () => layout.route().type === "home"
  createEffect(on(shell.sidePanelRevision, () => setView({ details: true, inspector: true }), { defer: true }))
  const controllerPanel = () => {
    if (view.details) setView("details", false)
    else shell.setSidePanel("review")
  }

  return (
    <div class="halo-workspace" data-native-window={platform.platform === "desktop" ? "true" : undefined}>
      <HaloAurora mode={theme.mode} />
      <HaloLens />
      <div class="halo-window" classList={{ "rail-open": view.rail, "inspector-open": view.inspector }}>
        <header class="halo-bar" classList={{ "has-native-lights": mac() }} data-tauri-drag-region>
          <Show when={platform.platform === "web"}><span class="halo-lights" aria-hidden="true"><i /><i /><i /></span></Show>
          <button type="button" class="halo-icon-button halo-rail-toggle" aria-label={language.t("halo.navigation")} aria-controls="halo-rail" aria-expanded={view.rail} onClick={() => setView({ rail: !view.rail, inspector: false })}><HaloIcon path={haloIcons.rail} /></button>
          <span class="halo-window-title">{language.t("halo.windowTitle", { name: view.section === "today" && title() || language.t(`halo.${view.section}`) })}</span>
          <div class="halo-bar-actions">
            <button type="button" class="halo-icon-button" aria-label={language.t("halo.search")} onClick={shell.togglePalette}><span>{language.t("halo.search")}</span> <kbd>{keyHint()}</kbd></button>
            <button type="button" class="halo-icon-button" aria-label={language.t("halo.theme")} onClick={toggleTheme}><HaloIcon path={haloIcons[theme.mode()]} /></button>
            <button type="button" class="halo-icon-button halo-inspector-toggle" aria-label={language.t("halo.inspector")} aria-controls="halo-inspector" aria-expanded={view.inspector} onClick={() => setView({ inspector: !view.inspector, rail: false })}><HaloIcon path={haloIcons.inspector} /></button>
          </div>
        </header>
        <aside class="halo-rail" id="halo-rail">
          <nav class="halo-nav" aria-label={language.t("halo.navigation")}>
            <i class="halo-selection halo-glass" aria-hidden="true" style={{ height: `${view.marker.height}px`, transform: `translateY(${view.marker.top}px)` }} />
            <For each={sections}>{(section) => (
              <button type="button" ref={(node) => (navButtons[section] = node)} aria-current={section === view.section ? "page" : undefined} onClick={() => go(section)}>
                <HaloIcon path={haloIcons[section]} />
                {language.t(`halo.${section}`)}
                <Show when={section === "today" && running() > 0}><span class="halo-badge">{running()}</span></Show>
              </button>
            )}</For>
          </nav>
          <section class="halo-recent">
            <h2>{language.t("halo.recent")}</h2>
            <For each={recent()} fallback={<p>{language.t("halo.noRecent")}</p>}>
              {(entry) => (
                <A href={sessionHref(server.key, entry.session.id)} onClick={() => go("today")}>
                  <i classList={{ active: sync().session.data.session_working(entry.session.id), alert: !!sync().session.data.question[entry.session.id]?.length || !!sync().session.data.permission[entry.session.id]?.length }} aria-hidden="true" />
                  <span>{sessionTitle(entry.session.title)}</span>
                </A>
              )}
            </For>
          </section>
          <div class="halo-rail-footer">
            <button type="button" class="halo-icon-button" onClick={() => newDraft()}><HaloIcon path={haloIcons.plus} />{language.t("command.session.new")}</button>
            <button type="button" class="halo-icon-button" onClick={shell.toggleSettings}>{language.t("sidebar.settings")}</button>
          </div>
        </aside>
        <main class="halo-main">
          <div id="ses" class="halo-route" hidden={view.section !== "today"}>
            <Show when={!isHome()} fallback={
              <>
                <div class="halo-scroll halo-welcome">
                  <h1 class="halo-reveal">{language.t("halo.welcome")}</h1>
                  <p>{language.t(directory() ? "halo.ready" : "halo.chooseProject")}</p>
                  <button type="button" class="halo-button" onClick={() => newDraft("", true)}>{language.t("command.project.open")}</button>
                </div>
                <form class="halo-composer halo-glass" onSubmit={(event) => { event.preventDefault(); if (view.prompt.trim()) newDraft(view.prompt.trim()) }}>
                  <HaloOrb size={26} />
                  <input aria-label={language.t("halo.prompt")} placeholder={language.t("halo.prompt")} value={view.prompt} onInput={(event) => setView("prompt", event.currentTarget.value)} />
                  <button type="button" class="halo-key" onClick={shell.togglePalette} aria-label={language.t("halo.search")}><kbd>{keyHint()}</kbd></button>
                  <button type="submit" class="halo-send" disabled={!view.prompt.trim()} aria-label={language.t("halo.continue")}><HaloIcon path={haloIcons.arrow} /></button>
                </form>
              </>
            }>
              <Suspense fallback={<div class="halo-scroll" role="status">{language.t("halo.loading")}</div>}>{props.children}</Suspense>
            </Show>
          </div>
          <Show when={view.section !== "today" && view.section} keyed>
            {(section) => <div class="halo-scroll halo-section halo-section-enter">
              <h1 class="halo-reveal">{language.t(`halo.${section}`)}</h1>
              <Switch>
                <Match when={section === "runs"}>
                  <ul class="halo-list halo-runs" aria-label={language.t("halo.runs")}>
                    <For each={records()} fallback={<li>{language.t("moss.rail.noSessions")}</li>}>
                      {(entry) => <li><A href={sessionHref(server.key, entry.session.id)} onClick={() => go("today")}>
                        <b>{sessionTitle(entry.session.title)}</b>
                        <small>{entry.projectName} · {language.t(sync().session.data.session_working(entry.session.id) ? "moss.rail.dot.run" : "moss.rail.dot.idle")}</small>
                      </A></li>}
                    </For>
                  </ul>
                  <details class="halo-projects">
                    <summary>{language.t("moss.home.projects")}</summary>
                    <ul class="halo-list">
                      <For each={layout.projects.list()}>
                        {(project) => <li><button type="button" onClick={() => newDraft("", false, project.worktree)}><b>{project.name || getFilename(project.worktree)}</b><HaloIcon path={haloIcons.arrow} /></button></li>}
                      </For>
                    </ul>
                    <button type="button" class="halo-button" onClick={() => newDraft("", true)}>{language.t("command.project.open")}</button>
                  </details>
                </Match>
                <Match when={view.section !== "runs"}>
                  <ServerSDKProvider server={activeServer}>
                    <ServerSyncProvider server={activeServer}>
                      <Switch>
                        <Match when={view.section === "agents"}><AgentDirectory directory={directory()} /></Match>
                        <Match when={view.section === "memory"}><MemoryDirectory directory={directory()} /></Match>
                        <Match when={view.section === "skills"}><SkillDirectory directory={directory()} /></Match>
                      </Switch>
                    </ServerSyncProvider>
                  </ServerSDKProvider>
                </Match>
              </Switch>
            </div>}
          </Show>
        </main>
        <aside class="halo-inspector" id="halo-inspector">
          <ServerSDKProvider server={activeServer}>
            <ServerSyncProvider server={activeServer}>
              <Show when={view.section !== "today" || !view.details || !focusedSession()} fallback={<Suspense><div class="halo-inspector-details"><PanelsBoard /></div></Suspense>}>
                <HaloInspector sessionID={activeID()} directory={directory()} />
              </Show>
            </ServerSyncProvider>
          </ServerSDKProvider>
          <Show when={view.section === "today" && focusedSession()}><button type="button" class="halo-button halo-details" aria-pressed={view.details} onClick={controllerPanel}>{language.t(view.details ? "halo.summary" : "halo.details")}</button></Show>
        </aside>
      </div>
      <Suspense><OverlaysBoard /></Suspense>
    </div>
  )
}

function AgentDirectory(props: { directory?: string }) {
  const sync = useServerSync()
  const language = useLanguage()
  const agents = () => props.directory ? sync().child(props.directory)[0].agent : []
  return (
    <ul class="halo-list">
      <For each={agents().filter((agent) => !agent.hidden)} fallback={<li>{language.t("halo.noAgents")}</li>}>
        {(agent) => <li><b>{agent.name}</b><small>{agent.description || agent.mode}</small></li>}
      </For>
    </ul>
  )
}

function MemoryDirectory(props: { directory?: string }) {
  const sync = useServerSync()
  const language = useLanguage()
  const instructions = () => (props.directory ? sync().child(props.directory)[0].config.instructions : sync().data.config.instructions) ?? []
  return (
    <ul class="halo-list">
      <For each={instructions()} fallback={<li>{language.t("halo.noMemory")}</li>}>
        {(rule) => <li><b>{rule}</b><small>{language.t("halo.instruction")}</small></li>}
      </For>
    </ul>
  )
}

function SkillDirectory(props: { directory?: string }) {
  const sdk = useServerSDK()
  const language = useLanguage()
  const skills = createQuery(() => ({
    queryKey: [sdk().scope, props.directory, "halo-skills"],
    enabled: !!sdk().protocolKind(),
    queryFn: async () => {
      const client = sdk().client
      if (sdk().protocolKind() === "v1") return (await client.app.skills({ directory: props.directory }, { throwOnError: true })).data
      return (await client.v2.skill.list({ location: { directory: props.directory } }, { throwOnError: true })).data.data
    },
  }))
  return (
    <ul class="halo-list">
      <For each={skills.data} fallback={<li>{language.t(skills.isError ? "halo.skillsError" : skills.isPending ? "halo.loading" : "halo.noSkills")}</li>}>
        {(skill) => <li><b>{skill.name}</b><small>{skill.description}</small></li>}
      </For>
    </ul>
  )
}

function HaloInspector(props: { sessionID?: string; directory?: string }) {
  const sync = useServerSync()
  const sdk = useServerSDK()
  const language = useLanguage()
  const providers = useProviders(() => props.directory)
  const sessionLinks = createMemo(() => {
    if (!props.sessionID) return []
    return Object.values(sync().session.data.info).filter((item) => item?.parentID === props.sessionID)
  })
  const context = createMemo(() => getSessionContext(sync().session.data.message[props.sessionID ?? ""] ?? [], [...providers.all().values()]))
  const agents = () => (props.directory ? sync().child(props.directory, { bootstrap: false })[0].agent : []).filter((agent) => !agent.hidden)
  return (
    <>
      <section>
        <h2>{language.t("halo.agents")}</h2>
        <For each={sessionLinks()} fallback={
          <For each={agents().slice(0, 4)} fallback={<p>{language.t("halo.noActiveAgents")}</p>}>
            {(agent) => <div class="halo-agent"><HaloOrb size={22} /><b>{agent.name}</b><small>{agent.description || agent.mode}</small></div>}
          </For>
        }>
          {(item) => <Show when={item}>{(session) => {
            const working = () => sync().session.data.session_working(session().id)
            const waiting = () => !!sync().session.data.permission[session().id]?.length || !!sync().session.data.question[session().id]?.length
            return (
              <A class="halo-agent" href={sessionHref(ServerConnection.key(sdk().server), session().id)}>
                <HaloOrb size={22} active={working()} />
                <b>{sessionTitle(session().title)}</b>
                <small classList={{ "halo-shiny": working() }}>{language.t(waiting() ? "moss.rail.dot.need" : working() ? "moss.rail.dot.run" : "moss.rail.dot.idle")}</small>
                <Show when={working()}><span class="halo-track halo-indeterminate" aria-hidden="true"><i /></span></Show>
              </A>
            )
          }}</Show>}
        </For>
      </section>
      <section>
        <h2>{language.t("halo.context")}</h2>
        <Show when={context()} fallback={<p>{language.t("halo.noContext")}</p>}>
          {(value) => (
            <>
              <div class="halo-token-count">{fmtTokens(value().total)} <small>{language.t(value().limit ? "halo.tokenLimit" : "halo.tokens", { limit: fmtTokens(value().limit ?? undefined) })}</small></div>
              <Show when={value().usage !== null}><div class="halo-track" role="meter" aria-label={language.t("halo.context")} aria-valuenow={Math.min(100, value().usage ?? 0)} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${value().usage}%` }} /></div></Show>
            </>
          )}
        </Show>
      </section>
    </>
  )
}
