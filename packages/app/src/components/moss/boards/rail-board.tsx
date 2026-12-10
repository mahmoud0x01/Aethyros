// wave-2 owner: rail-board — moss left rail content.
//
// Inner content for the shell-owned `aside.rail` (brand, command palette
// trigger, project/session list, new-session action, settings/help). Data
// access mirrors `@/components/ocv2/rail`: projects from useLayout, per-project
// child stores, session dots from real question/permission/working/unseen
// state, navigation through sessionHref. The mock's global "View all sessions"
// row opens the real server-wide home index; per-project overflow expands
// in place. Child session
// stores are warmed by the layout context on mount, so counts and dots fill in
// as stores load.
import { For, Show, createMemo } from "solid-js"
import { useNavigate } from "@solidjs/router"
import { createStore } from "solid-js/store"
import { getFilename } from "@opencode-ai/core/util/path"
import { useLayout, type LocalProject } from "@/context/layout"
import { useLanguage } from "@/context/language"
import { useServer } from "@/context/server"
import { useServerSync } from "@/context/server-sync"
import { useNotification } from "@/context/notification"
import { usePermission } from "@/context/permission"
import { usePlatform } from "@/context/platform"
import { useCommand } from "@/context/command"
import { useTabs } from "@/context/tabs"
import { useDirectoryPicker } from "@/components/directory-picker"
import { sessionHref } from "@/utils/session-route"
import { sessionTitle } from "@/utils/session-title"
import { sessionPermissionRequest, sessionQuestionRequest } from "@/pages/session/composer/session-request-tree"
import type { Session } from "@opencode-ai/sdk/v2/client"
import { useShellState } from "../shell-state"
import { workingDescendant } from "./session-activity"

export type RailStatus = "attention" | "working" | "waiting" | "done" | "idle"

// moss dot classes in moss.css: s-need (needs you), s-run (working),
// s-done (unseen fresh output), s-idle. Shared with the home board rows.
export const DOT_CLASS: Record<RailStatus, string> = {
  attention: "s-need",
  working: "s-run",
  waiting: "s-wait",
  done: "s-done",
  idle: "s-idle",
}

export const DOT_LABEL: Record<RailStatus, "moss.rail.dot.need" | "moss.rail.dot.run" | "moss.rail.dot.wait" | "moss.rail.dot.done" | "moss.rail.dot.idle"> = {
  attention: "moss.rail.dot.need",
  working: "moss.rail.dot.run",
  waiting: "moss.rail.dot.wait",
  done: "moss.rail.dot.done",
  idle: "moss.rail.dot.idle",
}

export function RailBoard() {
  const shell = useShellState()
  const language = useLanguage()
  const platform = usePlatform()
  const navigate = useNavigate()

  return (
    <>
      <div class="brand">
        opencode<i aria-hidden="true">fork</i>
      </div>
      <button type="button" class="search" onClick={shell.togglePalette}>
        <span>{language.t("ocv2.rail.search")}</span>
        <kbd>⌘K</kbd>
      </button>
      <div class="mut" style={{ padding: "0 8px", "font-weight": "700" }}>
        {language.t("moss.rail.section")}
      </div>
      <RailProjects />
      <button type="button" class="row mut" onClick={() => navigate("/?sessions=all")}>{language.t("moss.rail.viewAll")}</button>
      <div class="sp" />
      <RailNewSession />
      <div class="foot">
        <button type="button" class="btn q" style={{ flex: "1" }} onClick={shell.toggleSettings}>
          {language.t("sidebar.settings")}
        </button>
        <button
          type="button"
          class="btn q"
          style={{ flex: "1" }}
          onClick={() => platform.openExternal("https://opencode.ai/docs")}
        >
          {language.t("sidebar.help")}
        </button>
      </div>
    </>
  )
}

function RailProjects() {
  const layout = useLayout()
  return <For each={layout.projects.list()}>{(project) => <RailProject project={project} />}</For>
}

function RailProject(props: { project: LocalProject }) {
  const language = useLanguage()
  const sync = useServerSync()
  const [state, setState] = createStore({ all: false })
  const [data] = sync().child(props.project.worktree, { bootstrap: false })
  const name = () => props.project.name || getFilename(props.project.worktree)

  const sessions = createMemo<Session[]>(() =>
    data.session
      .filter((item) => !item.parentID && !item.time.archived)
      .toSorted((a, b) => b.time.updated - a.time.updated),
  )
  const visible = createMemo(() => (state.all ? sessions() : sessions().slice(0, 4)))

  return (
    <div class="proj">
      <div class="pn">
        {name()} <span>{sessions().length}</span>
      </div>
      <For each={visible()}>{(session) => <RailSession session={session} sessions={data.session} />}</For>
      <Show when={sessions().length > 4}>
        <button
          type="button"
          class="row mut"
          onClick={() => {
            if (state.all) {
              setState("all", false)
              return
            }
            // Load the whole project's list so the expansion is real data.
            void sync().project.loadSessions(props.project.worktree, { limit: 200 })
            setState("all", true)
          }}
        >
          {state.all ? language.t("moss.rail.viewLess") : language.t("sidebar.project.viewAllSessions")}
        </button>
      </Show>
    </div>
  )
}

function RailSession(props: { session: Session; sessions: Session[] }) {
  const layout = useLayout()
  const language = useLanguage()
  const server = useServer()
  const sync = useServerSync()
  const notification = useNotification()
  const permission = usePermission()

  const active = createMemo(() => {
    const current = layout.route()
    return current.type === "session" && current.sessionId === props.session.id
  })

  const status = createMemo<RailStatus>(() => {
    // Needs-you propagates through sub-sessions the same way ocv2's rail does:
    // tree requests are resolved against this project's child session list.
    const needsYou =
      notification.session.unseenHasError(props.session.id) ||
      !!sessionQuestionRequest(props.sessions, sync().session.data.question, props.session.id) ||
      !!sessionPermissionRequest(
        props.sessions,
        sync().session.data.permission,
        props.session.id,
        (request) => !permission.autoResponds(request, props.session.directory),
      )
    if (needsYou) return "attention"
    const store = sync().session.data
    const working = store.session_working(props.session.id)
    const last = store.message[props.session.id]?.at(-1)
    if (working && last && store.part[last.id]?.some(part => part.type === "tool" && part.tool === "idle" && part.state.status === "running")) return "waiting"
    if (working) return "working"
    if (workingDescendant([...props.sessions, ...Object.values(store.info).flatMap(info => info ? [info] : [])], props.session.id, id => store.session_working(id))) return "waiting"
    if (notification.session.unseenCount(props.session.id)) return "done"
    return "idle"
  })

  return (
    <a
      href={sessionHref(server.key, props.session.id)}
      class="row"
      classList={{ on: active() }}
      data-session-state={status()}
      aria-current={active() ? "page" : undefined}
      title={`${sessionTitle(props.session.title)} · ${language.t(DOT_LABEL[status()])}`}
    >
      <span
        class={`dot ${DOT_CLASS[status()]}`}
        role="img"
        aria-label={language.t(DOT_LABEL[status()])}
      />
      {sessionTitle(props.session.title)}
    </a>
  )
}

function RailNewSession() {
  const language = useLanguage()
  const layout = useLayout()
  const server = useServer()
  const tabs = useTabs()
  const command = useCommand()
  const sync = useServerSync()
  const pickDirectory = useDirectoryPicker()

  command.register("moss-rail", () => [
    {
      id: "project.open",
      title: language.t("command.project.open"),
      keybind: "mod+o",
      onSelect: () => {
        const connection = server.current
        if (!connection) return
        pickDirectory({
          server: connection,
          title: language.t("command.project.open"),
          multiple: true,
          onSelect: (result) => {
            const directories = Array.isArray(result) ? result : result ? [result] : []
            directories.forEach((directory) => layout.projects.open(directory))
            if (directories[0]) void tabs.newDraft({ server: server.key, directory: directories[0] }, "")
          },
        })
      },
    },
  ])

  return (
    <button
      type="button"
      class="btn"
      onClick={() => {
        const current = layout.route()
        const directory = current.type === "session" ? sync().session.data.info[current.sessionId]?.directory : undefined
        const target = directory ?? layout.projects.list()[0]?.worktree
        if (target) void tabs.newDraft({ server: server.key, directory: target }, "")
        if (!target) command.trigger("project.open")
      }}
    >
      {language.t("command.session.new")}
    </button>
  )
}
