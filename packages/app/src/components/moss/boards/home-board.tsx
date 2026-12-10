// wave-2 owner: home-board — moss home/draft-area board content.
//
// Exported as `HomeBoard` for the shell to lazy-load on the home route. Inner
// content only (headline + two-column split); the shell owns the full-board
// container. Live data: projects from useLayout, the home session index fed by
// `loadHomeSessionIndex` over the focused server's v2 session.list (same wiring
// as pages/home), and dot status from real question/permission/working/unseen
// state. Anti-fake omissions (single line): the mock's multi-server rows
// (Studio · Online, Box · offline, …) are dropped — the moss shell is scoped to
// one connected server and those entries have no live equivalent to render.
import { For, Show, createMemo } from "solid-js"
import { useNavigate, useSearchParams } from "@solidjs/router"
import { useQuery } from "@tanstack/solid-query"
import { DateTime } from "luxon"
import { getFilename } from "@opencode-ai/core/util/path"
import { useServer } from "@/context/server"
import { useServerSync } from "@/context/server-sync"
import { useServerSDK } from "@/context/server-sdk"
import { useLayout, type LocalProject } from "@/context/layout"
import { useNotification } from "@/context/notification"
import { usePermission } from "@/context/permission"
import { useCommand } from "@/context/command"
import { useTabs } from "@/context/tabs"
import { useLanguage } from "@/context/language"
import { loadHomeSessionIndex, retainHomeSessions, type HomeSessionEvents } from "@/context/global-sync/home-session-index"
import { useDirectoryPicker } from "@/components/directory-picker"
import { sessionHref } from "@/utils/session-route"
import { sessionTitle } from "@/utils/session-title"
import { sessionPermissionRequest, sessionQuestionRequest } from "@/pages/session/composer/session-request-tree"
import type { Session } from "@opencode-ai/sdk/v2/client"
import { DOT_CLASS, DOT_LABEL, type RailStatus } from "./rail-board"

const HOME_SESSION_LIMIT = 64

type HomeRecord = { session: Session; projectName: string }
type HomeGroup = { id: "today" | "yesterday" | "older"; labelKey: "moss.home.today" | "moss.home.yesterday" | "moss.home.older"; records: HomeRecord[] }

export function HomeBoard() {
  const language = useLanguage()

  return (
    <>
      <h1 class="big">
        {language.t("moss.home.headline1")}
        <br />
        {language.t("moss.home.headline2")}
      </h1>
      <div class="split">
        <HomeProjects />
        <HomeSessions />
      </div>
    </>
  )
}

function HomeProjects() {
  const language = useLanguage()
  const layout = useLayout()
  const projects = layout.projects.list
  const closed = layout.projects.recentlyClosed

  return (
    <div class="col">
      <h2>{language.t("moss.home.projects")}</h2>
      <For each={projects()}>{(project) => <HomeProjectRow project={project} />}</For>
      <Show when={projects().length === 0}>
        <span class="row mut">{language.t("moss.home.empty")}</span>
      </Show>
      <Show when={closed().length > 0}>
        <div class="grp2">{language.t("moss.home.recentlyClosed")}</div>
        <For each={closed()}>
          {(project) => (
            <button type="button" class="row mut" onClick={() => layout.projects.open(project.worktree)}>
              {project.name || getFilename(project.worktree)} · {language.t("moss.home.reAdd")}
            </button>
          )}
        </For>
      </Show>
      <HomeAddProject />
    </div>
  )
}

function HomeProjectRow(props: { project: LocalProject }) {
  const language = useLanguage()
  const server = useServer()
  const sync = useServerSync()
  const notification = useNotification()
  const permission = usePermission()
  const tabs = useTabs()
  const navigate = useNavigate()
  const [data] = sync().child(props.project.worktree, { bootstrap: false })

  const sessions = createMemo<Session[]>(() =>
    data.session
      .filter((item) => !item.parentID && !item.time.archived)
      .toSorted((a, b) => b.time.updated - a.time.updated),
  )

  // Status dot reflects the project's most recent top-level session, resolved
  // against the same real question/permission/working/unseen state as the rail
  // (RailSession logic: tree requests propagate through this project's child
  // session list).
  const status = createMemo<RailStatus>(() => {
    const latest = sessions()[0]
    if (!latest) return "idle"
    const needsYou =
      notification.session.unseenHasError(latest.id) ||
      !!sessionQuestionRequest(data.session, sync().session.data.question, latest.id) ||
      !!sessionPermissionRequest(
        data.session,
        sync().session.data.permission,
        latest.id,
        (request) => !permission.autoResponds(request, latest.directory),
      )
    if (needsYou) return "attention"
    if (sync().session.data.session_working(latest.id)) return "working"
    if (notification.session.unseenCount(latest.id)) return "done"
    return "idle"
  })

  const open = () => {
    const target = sessions()[0]
    if (target) navigate(sessionHref(server.key, target.id))
    else void tabs.newDraft({ server: server.key, directory: props.project.worktree }, "")
  }

  return (
    <button type="button" class="row" onClick={open}>
      <span class={`dot ${DOT_CLASS[status()]}`} role="img" aria-label={language.t(DOT_LABEL[status()])} />
      {props.project.name || getFilename(props.project.worktree)}
      <span class="mut" style={{ "margin-left": "auto" }}>
        {sessions().length}
      </span>
    </button>
  )
}

function HomeAddProject() {
  const language = useLanguage()
  const layout = useLayout()
  const server = useServer()
  const pickDirectory = useDirectoryPicker()

  return (
    <button
      type="button"
      class="btn q"
      style={{ "margin-top": "8px" }}
      onClick={() => {
        const connection = server.current
        if (!connection) return
        pickDirectory({
          server: connection,
          title: language.t("moss.home.addProject"),
          multiple: true,
          onSelect: (result) => {
            const directories = Array.isArray(result) ? result : result ? [result] : []
            directories.forEach((directory) => layout.projects.open(directory))
          },
        })
      }}
    >
      {language.t("moss.home.addProject")}
    </button>
  )
}

export function useHomeSessionRecords(all: () => boolean) {
  const layout = useLayout()
  const sync = useServerSync()
  const serverSDK = useServerSDK()

  // Home session index wiring mirrors pages/home/home-sessions-controller:
  // a disabled events query plus an index query through the shared cache.
  const homeSessions = () => sync().homeSessions
  const eventLoad = useQuery(() => ({
    queryKey: homeSessions().eventsKey,
    queryFn: async (): Promise<HomeSessionEvents> => ({ sequence: 0, entries: [] }),
    initialData: { sequence: 0, entries: [] } satisfies HomeSessionEvents,
    enabled: false,
  }))
  const indexLoad = useQuery(() => ({
    queryKey: homeSessions().indexKey,
    queryFn: async ({ signal }) => {
      const cache = homeSessions()
      const eventSequence = cache.eventSequence()
      const index = await loadHomeSessionIndex(
        (input, options) => serverSDK().client.v2.session.list(input, options),
        eventSequence,
        signal,
      )
      cache.complete(eventSequence)
      return index
    },
    retry: false,
    staleTime: 30_000,
    refetchOnMount: true,
    refetchOnReconnect: true,
  }))
  const index = createMemo(() =>
    sync().homeSessions.sessions(indexLoad.data, eventLoad.data),
  )
  const records = createMemo<HomeRecord[]>(() => {
    const projects = layout.projects.list()
    return retainHomeSessions(index(), all() ? Number.MAX_SAFE_INTEGER : HOME_SESSION_LIMIT, Date.now()).flatMap((session) => {
      const project = projects.find(
        (item) => session.directory === item.worktree || session.directory.startsWith(`${item.worktree}/`),
      )
      if (!project && !all()) return []
      return [{ session, projectName: project ? project.name || getFilename(project.worktree) : getFilename(session.directory) }]
    })
  })

  return records
}

function HomeSessions() {
  const [search] = useSearchParams()
  const language = useLanguage()
  const records = useHomeSessionRecords(() => search.sessions === "all")
  const groups = createMemo<HomeGroup[]>(() => groupRecords(records()))

  return (
    <div class="col">
      <h2>{language.t("moss.home.sessions")}</h2>
      <For each={groups()}>
        {(group) => (
          <>
            <div class="grp2">{language.t(group.labelKey)}</div>
            <For each={group.records}>
              {(record) => <HomeSessionRow record={record} />}
            </For>
          </>
        )}
      </For>
      <Show when={groups().length === 0}>
        <div class="row mut">{language.t("moss.rail.noSessions")}</div>
      </Show>
      <HomeNewSession />
    </div>
  )
}

// Today / Yesterday / Older grouping by updated time, mirroring pages/home
// (which keeps this logic private, so it is reimplemented here with the same
// midnight boundaries).
function groupRecords(records: HomeRecord[]): HomeGroup[] {
  const startToday = DateTime.now().startOf("day")
  const startYesterday = startToday.minus({ days: 1 })
  const buckets: HomeGroup[] = [
    { id: "today", labelKey: "moss.home.today", records: [] },
    { id: "yesterday", labelKey: "moss.home.yesterday", records: [] },
    { id: "older", labelKey: "moss.home.older", records: [] },
  ]
  for (const record of records) {
    const updated = DateTime.fromMillis(record.session.time.updated)
    if (updated >= startToday) buckets[0].records.push(record)
    else if (updated >= startYesterday) buckets[1].records.push(record)
    else buckets[2].records.push(record)
  }
  return buckets.filter((bucket) => bucket.records.length > 0)
}

function HomeSessionRow(props: { record: HomeRecord }) {
  const language = useLanguage()
  const server = useServer()
  const sync = useServerSync()
  const notification = useNotification()
  const permission = usePermission()
  const navigate = useNavigate()

  // Direct per-session check; deep sub-session propagation stays on the rail
  // (which resolves tree requests against full child-store lists).
  const status = createMemo<RailStatus>(() => {
    const id = props.record.session.id
    if (
      notification.session.unseenHasError(id) ||
      sync().session.data.question[id]?.some(() => true) ||
      sync().session.data.permission[id]?.some(
        (request) => !permission.autoResponds(request, props.record.session.directory),
      )
    )
      return "attention"
    if (sync().session.data.session_working(id)) return "working"
    if (notification.session.unseenCount(id)) return "done"
    return "idle"
  })

  return (
    <button type="button" class="row" onClick={() => navigate(sessionHref(server.key, props.record.session.id))} title={sessionTitle(props.record.session.title)}>
      <span class={`dot ${DOT_CLASS[status()]}`} role="img" aria-label={language.t(DOT_LABEL[status()])} />
      {sessionTitle(props.record.session.title)}
      <span class="mut" style={{ "margin-left": "auto" }}>
        {props.record.projectName} · {language.t(DOT_LABEL[status()])}
      </span>
    </button>
  )
}

function HomeNewSession() {
  const language = useLanguage()
  const layout = useLayout()
  const server = useServer()
  const tabs = useTabs()
  const command = useCommand()

  return (
    <button
      type="button"
      class="btn"
      style={{ "margin-top": "8px", "align-self": "flex-start" }}
      onClick={() => {
        const target = layout.projects.list()[0]?.worktree
        if (target) void tabs.newDraft({ server: server.key, directory: target }, "")
        else command.trigger("project.open")
      }}
    >
      {language.t("command.session.new")}
    </button>
  )
}
