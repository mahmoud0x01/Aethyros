import { A, useLocation, useParams } from "@solidjs/router"
import { createMemo, For, Show } from "solid-js"
import { createStore } from "solid-js/store"
import { useDialog } from "@opencode-ai/ui/context/dialog"
import { Icon } from "@opencode-ai/ui/icon"
import { Avatar } from "@opencode-ai/ui/avatar"
import { getFilename } from "@opencode-ai/core/util/path"
import { getAvatarColors, useLayout, type LocalProject } from "@/context/layout"
import { useLanguage } from "@/context/language"
import { useServer } from "@/context/server"
import { useServerSync } from "@/context/server-sync"
import { useNotification } from "@/context/notification"
import { usePermission } from "@/context/permission"
import { usePlatform } from "@/context/platform"
import { useCommand } from "@/context/command"
import { useDirectoryPicker } from "@/components/directory-picker"
import { useTabs, tabKey } from "@/context/tabs"
import { sessionHref } from "@/utils/session-route"
import { sessionTitle } from "@/utils/session-title"
import { getProjectAvatarSource } from "@/pages/layout/helpers"
import { sessionPermissionRequest, sessionQuestionRequest } from "@/pages/session/composer/session-request-tree"

export function Ocv2Rail() {
  const layout = useLayout()
  const language = useLanguage()
  const command = useCommand()
  const dialog = useDialog()
  const platform = usePlatform()
  const server = useServer()
  const tabs = useTabs()
  const params = useParams()
  const location = useLocation()
  const sessionSync = useServerSync()
  const projects = layout.projects.list
  const pickDirectory = useDirectoryPicker()
  command.register("ocv2-rail", () => [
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
    <aside
      class="ocv2-rail"
      classList={{ "ocv2-rail-collapsed": !layout.sidebar.opened() }}
      aria-label={language.t("ocv2.rail.projects")}
    >
      <div class="ocv2-brand">
        <i aria-hidden="true" />
        <span>opencode</span>
        <b>FORK</b>
      </div>
      <button type="button" class="ocv2-command" onClick={command.show} aria-label={language.t("command.palette")}>
        <span>{language.t("ocv2.rail.search")}</span>
        <kbd>{command.keybind("command.palette")}</kbd>
        <Icon name="magnifying-glass" size="small" />
      </button>
      <nav class="ocv2-rail-scroll">
        <div class="ocv2-group-label">{language.t("ocv2.rail.projects")}</div>
        <For each={projects()}>{(project) => <Ocv2Project project={project} />}</For>
        <Show when={!projects().length}>
          <button type="button" class="ocv2-new-session" onClick={() => command.trigger("project.open")}>
            {language.t("command.project.open")}
          </button>
        </Show>
      </nav>
      <button
        type="button"
        class="ocv2-new-session"
        aria-label={language.t("command.session.new")}
        onClick={() => {
          const draft = tabs.store.find((tab) => tab.type === "draft" && tab.draftID === location.query.draftId)
          const directory = params.id
            ? sessionSync().session.get(params.id)?.directory
            : draft
              ? (tabs.info[tabKey(draft)]?.directory ?? (draft.type === "draft" ? draft.directory : undefined))
              : undefined
          const target = directory ?? projects()[0]?.worktree
          if (target) void tabs.newDraft({ server: server.key, directory: target }, "")
          if (!target) command.trigger("project.open")
        }}
      >
        <Icon name="plus-small" size="small" />
        <span>{language.t("command.session.new")}</span>
      </button>
      <footer class="ocv2-rail-footer">
        <button
          type="button"
          aria-label={language.t("sidebar.settings")}
          onClick={async () => {
            const { DialogSettings } = await import("@/components/dialog-settings")
            dialog.show(() => <DialogSettings />)
          }}
        >
          <Icon name="settings-gear" size="small" />
          <span>{language.t("sidebar.settings")}</span>
        </button>
        <button
          type="button"
          aria-label={language.t("sidebar.help")}
          onClick={() => platform.openExternal("https://opencode.ai/docs")}
        >
          <Icon name="help" size="small" />
          <span>{language.t("sidebar.help")}</span>
        </button>
      </footer>
    </aside>
  )
}

function Ocv2Project(props: { project: LocalProject }) {
  const language = useLanguage()
  const layout = useLayout()
  const sync = useServerSync()
  const notification = useNotification()
  const permission = usePermission()
  const server = useServer()
  const params = useParams()
  const [state, setState] = createStore({ all: false })
  const [data] = sync().child(props.project.worktree, { bootstrap: false })
  const name = () => props.project.name || getFilename(props.project.worktree)
  const avatarColors = () =>
    props.project.icon?.color
      ? getAvatarColors(props.project.icon.color)
      : { background: "#2f7cf6", foreground: "white" }
  const sessions = createMemo(() =>
    data.session.filter((s) => !s.parentID && !s.time.archived).toSorted((a, b) => b.time.updated - a.time.updated),
  )
  return (
    <section class="ocv2-project">
      <button
        type="button"
        class="ocv2-project-label"
        title={props.project.worktree}
        onClick={() => {
          if (layout.sidebar.opened()) {
            props.project.expanded
              ? layout.projects.collapse(props.project.worktree)
              : layout.projects.expand(props.project.worktree)
            return
          }
          layout.sidebar.open()
        }}
        aria-expanded={props.project.expanded}
      >
        <span>{name()}</span>
        <Icon name={props.project.expanded ? "chevron-down" : "chevron-right"} size="small" />
      </button>
      <Show when={props.project.expanded || !layout.sidebar.opened()}>
        <For each={state.all ? sessions() : sessions().slice(0, 6)}>
          {(session) => {
            const needsYou = createMemo(
              () =>
                notification.session.unseenHasError(session.id) ||
                !!sessionQuestionRequest(data.session, sync().session.data.question, session.id) ||
                !!sessionPermissionRequest(
                  data.session,
                  sync().session.data.permission,
                  session.id,
                  (request) => !permission.autoResponds(request, session.directory),
                ),
            )
            const working = () => !needsYou() && sync().session.data.session_working(session.id)
            const status = () =>
              needsYou()
                ? "attention"
                : working()
                  ? "running"
                  : notification.session.unseenCount(session.id)
                    ? "done"
                    : "idle"
            return (
              <A
                href={sessionHref(server.key, session.id)}
                class="ocv2-session-link"
                classList={{ on: params.id === session.id }}
                aria-current={params.id === session.id ? "page" : undefined}
                title={sessionTitle(session.title)}
              >
                <Avatar
                  class="ocv2-letter"
                  aria-hidden="true"
                  fallback={name().toUpperCase()}
                  src={getProjectAvatarSource(props.project.id, props.project.icon)}
                  {...avatarColors()}
                />
                <span class="ocv2-session-name">{sessionTitle(session.title)}</span>
                <i
                  class="ocv2-session-dot"
                  data-status={status()}
                  role="img"
                  aria-label={language.t(`ocv2.status.${status()}`)}
                />
              </A>
            )
          }}
        </For>
        <div class="ocv2-project-footer">
          <button
            type="button"
            onClick={() => {
              setState("all", true)
              void sync().project.loadSessions(props.project.worktree, { limit: 200 })
            }}
          >
            {language.t("sidebar.project.viewAllSessions")}
          </button>
          <button type="button" onClick={() => notification.project.markViewed(props.project.worktree)}>
            {language.t("sidebar.project.clearNotifications")}
          </button>
        </div>
      </Show>
    </section>
  )
}
