// wave-2 owner: panels — moss side panel (Review | Context).
//
// Content for the shell-owned `aside.side`. Tab state comes from the shared
// shell store (`useShellState().sidePanel`), so the session board's header seg
// and this panel stay in sync. Real-data rule: only existing sources render —
// turn diffs come from the live session_diff store ("session.diff" events) with
// a last-user-message summary fallback, git/branch modes are gated on the
// project's real vcs status, and the mock's Resolve/Add comment block is
// omitted (no comment API is wired to the moss panels).
import { createEffect, createMemo, createSignal, For, Show, onCleanup } from "solid-js"
import { createQuery, useQueryClient } from "@tanstack/solid-query"
import { findLast } from "@opencode-ai/core/util/array"
import type {
  Message,
  Part,
  SnapshotFileDiff,
  ToolPart,
  UserMessage,
  VcsFileDiff,
} from "@opencode-ai/sdk/v2/client"
import type { FileDiffInfo } from "@opencode-ai/client/promise"
import { fetchSessionExport, downloadSessionExport, sessionExportFilename } from "@/utils/session-export"
import { showToast } from "@/utils/toast"
import { useLanguage } from "@/context/language"
import { useLayout } from "@/context/layout"
import { useServerSDK } from "@/context/server-sdk"
import { useServerSync } from "@/context/server-sync"
import { useProviders } from "@/hooks/use-providers"
import { getSessionContext } from "@/components/session/session-context-metrics"
import {
  estimateSessionContextBreakdown,
  type SessionContextBreakdownKey,
} from "@/components/session/session-context-breakdown"
import { fmtTokens, fmtCost } from "../data"
import { useShellState } from "../shell-state"
import { ProviderIdentityControl } from "./provider-identity"
import { MossIcon } from "../icon"
import { createStore } from "solid-js/store"
import { useDialog } from "@opencode-ai/ui/context/dialog"
import { FileReader } from "./file-reader"

type ReviewDiff = FileDiffInfo | SnapshotFileDiff | VcsFileDiff
type ReviewMode = "turn" | "git" | "branch"

// Mock legend colors, mapped onto moss design tokens.
const BREAKDOWN_COLOR: Record<SessionContextBreakdownKey, string> = {
  system: "var(--ink)",
  user: "var(--acc)",
  assistant: "var(--ok)",
  tool: "var(--warn)",
  other: "var(--g3)",
}

const BREAKDOWN_LABEL: Record<SessionContextBreakdownKey, string> = {
  system: "moss.panels.breakdown.system",
  user: "moss.panels.breakdown.user",
  assistant: "moss.panels.breakdown.assistant",
  tool: "moss.panels.breakdown.tool",
  other: "moss.panels.breakdown.other",
}

const MODE_LABEL: Record<ReviewMode, "moss.panels.mode.git" | "moss.panels.mode.branch" | "moss.panels.mode.turn"> = {
  git: "moss.panels.mode.git",
  branch: "moss.panels.mode.branch",
  turn: "moss.panels.mode.turn",
}

const TOOL_STATUS_LABEL: Record<string, string> = {
  completed: "moss.panels.tool.done",
  running: "moss.panels.tool.running",
  error: "moss.panels.tool.error",
  pending: "moss.panels.tool.pending",
}

const isUserMessage = (message: Message): message is UserMessage => message.role === "user"
const isToolPart = (part: Part): part is ToolPart => part.type === "tool"

export function PanelsBoard() {
  const shell = useShellState()
  const language = useLanguage()
  const layout = useLayout()

  const sessionID = createMemo(() => {
    const current = layout.route()
    return current.type === "session" ? current.sessionId : undefined
  })

  const sideTabs = [
    { id: "review", labelKey: "moss.panels.tab.review" },
    { id: "files", labelKey: "moss.panels.tab.files" },
    { id: "context", labelKey: "moss.panels.tab.context" },
  ] as const

  return (
    <>
      <nav class="seg" data-name="sidetab">
        <For each={sideTabs}>
          {(tab) => (
            <button
              type="button"
              classList={{ on: shell.sidePanel() === tab.id }}
              onClick={() => shell.setSidePanel(tab.id)}
            >
              {language.t(tab.labelKey)}
            </button>
          )}
        </For>
      </nav>
      <Show when={sessionID()}>{id => <ProviderIdentityControl sessionID={id()} />}</Show>
      <Show when={shell.sidePanel() === "review" && sessionID()}>
        {(id) => <><ReviewPanel sessionID={id()} /><ContextPanel sessionID={id()} summaryOnly /></>}
      </Show>
      <Show when={shell.sidePanel() === "files" && sessionID()}>{(id) => <FilesPanel sessionID={id()} />}</Show>
      <Show when={shell.sidePanel() === "context" && sessionID()}>
        {(id) => <ContextPanel sessionID={id()} />}
      </Show>
    </>
  )
}

// ── Review ────────────────────────────────────────────────────────────────────

function ReviewPanel(props: { sessionID: string }) {
  const language = useLanguage()
  const sync = useServerSync()
  const serverSDK = useServerSDK()
  const dialog = useDialog()
  const [view, setView] = createStore({ filter: "" })

  const info = createMemo(() => sync().session.data.info[props.sessionID])
  const directory = createMemo(() => info()?.directory ?? sync().data.path.worktree)
  const child = createMemo(() => {
    const dir = directory()
    return dir ? sync().child(dir, { bootstrap: false })[0] : undefined
  })
  const vcs = createMemo(() => child()?.vcs)

  const gitEnabled = createMemo(() => {
    const dir = directory()
    const list = sync().data.project
    if (!dir) return false
    const project =
      list.find((item) => item.worktree === dir) ?? list.find((item) => dir.startsWith(`${item.worktree}/`))
    return project?.vcs === "git"
  })

  const visibleUserMessages = createMemo(() => {
    const revert = info()?.revert?.messageID
    const user = (sync().session.data.message[props.sessionID] ?? []).filter(isUserMessage)
    if (!revert) return user
    const boundary = user.findIndex((message) => message.id === revert)
    return boundary < 0 ? user : user.slice(0, boundary)
  })

  const turnDiffs = createMemo<ReviewDiff[]>(() => {
    const stored = sync().session.data.session_diff[props.sessionID]
    if (stored !== undefined) return stored
    const diffs = visibleUserMessages().at(-1)?.summary?.diffs
    return (diffs ?? []).filter((diff) => typeof diff.file === "string")
  })

  // Mode availability mirrors the legacy review modes: git/branch only exist
  // when the project is actually a git worktree, and branch only when the
  // current branch diverges from the default branch.
  const modes = createMemo<ReviewMode[]>(() => {
    const list: ReviewMode[] = []
    if (gitEnabled()) {
      list.push("git")
      const branch = vcs()
      if (branch?.branch && branch?.default_branch && branch.branch !== branch.default_branch) list.push("branch")
    }
    list.push("turn")
    return list
  })

  const [mode, setMode] = createSignal<ReviewMode>("git")
  const effectiveMode = createMemo<ReviewMode>(() => (modes().includes(mode()) ? mode() : "turn"))

  const vcsQuery = createQuery(() => {
    const current = effectiveMode()
    const dir = directory()
    const server = serverSDK()
    return {
      queryKey: [server.scope, "moss-vcs", dir, current] as const,
      enabled: !!dir && current !== "turn" && gitEnabled(),
      staleTime: 15_000,
      queryFn: async () => {
        if (!dir || current === "turn") return []
        const result = await server.api.vcs.diff({
          location: { directory: dir },
          mode: current === "git" ? "working" : "branch",
        })
        return result.data ?? []
      },
    }
  })

  usePanelRefresh(directory)
  createEffect(() => { props.sessionID; serverSDK().scope; setView("filter", "") })
  const diffs = createMemo(() =>
    (effectiveMode() === "turn" ? turnDiffs() : (vcsQuery.data ?? [])).flatMap(diff =>
      typeof diff.file === "string" ? [{ ...diff, file: diff.file }] : []),
  )

  const filtered = createMemo(() => diffs().filter(diff => diff.file.toLowerCase().includes(view.filter.toLowerCase())))
  const open = (file: string) => dialog.show(() => <FileReader directory={directory()!} owner={props.sessionID} files={diffs()} initial={file} changes />)

  return (
    <div id="revpanel">
      <div class="seg" data-name="review-modes">
        <For each={modes()}>
          {(entry) => (
            <button type="button" classList={{ on: effectiveMode() === entry }} onClick={() => setMode(entry)}>
              {language.t(MODE_LABEL[entry])}
            </button>
          )}
        </For>
      </div>
      <div class="moss-files-summary"><strong>{language.t("moss.reader.changed")}</strong><span>{diffs().length}</span><span class="chg"><span class="pl">+{diffs().reduce((n,file) => n + file.additions,0)}</span><span class="mi">−{diffs().reduce((n,file) => n + file.deletions,0)}</span></span></div>
      <label class="moss-file-filter"><MossIcon name="search" /><input aria-label={language.t("moss.reader.filter")} placeholder={language.t("moss.reader.filter")} value={view.filter} onInput={event => setView("filter",event.currentTarget.value)} /></label>
      <Show when={effectiveMode() !== "turn" && vcsQuery.isPending}><p class="mut" role="status">{language.t("common.loading")}</p></Show>
      <Show when={effectiveMode() !== "turn" && vcsQuery.error}><p role="alert">{vcsQuery.error?.message}</p></Show>
      <Show when={diffs().length > 0} fallback={<Show when={effectiveMode() === "turn" || (!vcsQuery.isPending && !vcsQuery.error)}><p class="mut moss-file-empty">{language.t("moss.panels.empty.review")}</p></Show>}>
        <For each={filtered()}>
          {(diff) => (
            <button type="button" class="moss-file-row" title={diff.file} onClick={() => open(diff.file)}>
              <MossIcon name="file" /><span>{diff.file.split("/").at(-1)}<small>{diff.file.split("/").slice(0,-1).join("/")}</small></span>
              <span class="chg">
                <span class="pl">+{diff.additions}</span> <span class="mi">−{diff.deletions}</span>
              </span>
            </button>
          )}
        </For>
      </Show>
      <Show when={!!diffs().length && !filtered().length}><p class="mut moss-file-empty">{language.t("moss.reader.noMatches")}</p></Show>
    </div>
  )
}

// ── Context ──────────────────────────────────────────────────────────────────

function ContextPanel(props: { sessionID: string; summaryOnly?: boolean }) {
  const language = useLanguage()
  const sync = useServerSync()
  const serverSDK = useServerSDK()

  const info = createMemo(() => sync().session.data.info[props.sessionID])
  const directory = createMemo(() => info()?.directory ?? sync().data.path.worktree)

  const messages = createMemo<Message[]>(() => sync().session.data.message[props.sessionID] ?? [])
  const parts = createMemo<Record<string, Part[] | undefined>>(() => sync().session.data.part)
  const providers = useProviders(() => directory() ?? undefined)

  const userMessages = createMemo(() => messages().filter(isUserMessage))
  const visibleUserMessages = createMemo(() => {
    const revert = info()?.revert?.messageID
    const user = userMessages()
    if (!revert) return user
    const boundary = user.findIndex((message) => message.id === revert)
    return boundary < 0 ? user : user.slice(0, boundary)
  })

  const systemPrompt = createMemo(
    () => findLast(visibleUserMessages(), (message) => !!message.system)?.system?.trim() || undefined,
  )

  const ctx = createMemo(() => getSessionContext(messages(), [...providers.all().values()]))

  const tokens = createMemo(() => ({
    limit: ctx()?.limit,
    total: ctx()?.total,
    input: ctx()?.input,
    output: ctx()?.message.tokens.output,
    reasoning: ctx()?.message.tokens.reasoning,
    cacheRead: ctx()?.message.tokens.cache.read,
  }))

  const breakdown = createMemo(() => {
    const current = ctx()
    if (!current?.input) return []
    return estimateSessionContextBreakdown({
      messages: messages(),
      parts: parts(),
      input: current.input,
      systemPrompt: systemPrompt(),
    })
  })

  const toolParts = createMemo<ToolPart[]>(() =>
    messages()
      .flatMap((message) => parts()[message.id] ?? [])
      .filter(isToolPart)
      .slice(-12)
      .toReversed(),
  )

  const exportSession = async () => {
    const dir = info()?.directory
    if (!dir) return
    try {
      const client = serverSDK().createClient({ directory: dir, throwOnError: true })
      const data = await fetchSessionExport({ sessionID: props.sessionID, client })
      const filename = sessionExportFilename(data.info)
      downloadSessionExport(filename, data)
      showToast({
        variant: "success",
        icon: "circle-check",
        title: language.t("toast.session.export.success.title"),
        description: language.t("toast.session.export.success.description", { filename }),
      })
    } catch (error) {
      showToast({
        variant: "error",
        title: language.t("toast.session.export.failed.title"),
        description: error instanceof Error ? error.message : language.t("toast.session.export.failed.description"),
      })
    }
  }

  return (
    <div id="ctxpanel">
      <Show when={ctx() ?? info()} fallback={<p class="mut">{language.t("moss.panels.empty.context")}</p>}>
        <div class="grid">
          <div>
            <span>{language.t("moss.panels.stat.contextLimit")}</span>
            <b>{tokens().limit ? fmtTokens(tokens().limit) : "—"}</b>
          </div>
          <div>
            <span>{language.t("moss.panels.stat.totalTokens")}</span>
            <b>{fmtTokens(tokens().total)}</b>
          </div>
          <div classList={{hide:props.summaryOnly}}>
            <span>{language.t("moss.panels.stat.inputOutput")}</span>
            <b>
              {fmtTokens(tokens().input)} / {fmtTokens(tokens().output)}
            </b>
          </div>
          <div classList={{hide:props.summaryOnly}}>
            <span>{language.t("moss.panels.stat.reasoningCache")}</span>
            <b>
              {fmtTokens(tokens().reasoning)} / {fmtTokens(tokens().cacheRead)}
            </b>
          </div>
          <div>
            <span>{language.t("moss.panels.stat.messages")}</span>
            <b>{messages().length}</b>
          </div>
          <div>
            <span>{language.t("moss.panels.stat.totalCost")}</span>
            <b>{fmtCost(info()?.cost)}</b>
          </div>
        </div>
      </Show>
      <Show when={breakdown().length > 0}>
        <p class="mut moss-metric-note">{language.t("moss.panels.estimated")}</p>
        <div class="bk">
          <For each={breakdown()}>
            {(segment) => <i style={{ width: `${segment.width}%`, background: BREAKDOWN_COLOR[segment.key] }} />}
          </For>
        </div>
        <div class="lg">
          <For each={breakdown()}>
            {(segment) => (
              <span style={{ "--c": BREAKDOWN_COLOR[segment.key] }}>
                {language.t(BREAKDOWN_LABEL[segment.key])} {Math.round(segment.percent)}%
              </span>
            )}
          </For>
        </div>
      </Show>
      <Show when={!props.summaryOnly && toolParts().length > 0}>
        <div class="grp">{language.t("moss.panels.activity.title")}</div>
        <For each={toolParts()}>
          {(part) => (
            <div class="fl">
              <b>{part.tool}</b>
              <span
                class="pill"
                classList={{
                  "p-ok": part.state.status === "completed",
                  "p-no": part.state.status === "error",
                }}
              >
                {language.t(TOOL_STATUS_LABEL[part.state.status] ?? TOOL_STATUS_LABEL.pending)}
              </span>
            </div>
          )}
        </For>
      </Show>
      <button type="button" class="btn q" onClick={() => void exportSession()}>
        {language.t("context.export.session")}
      </button>
    </div>
  )
}


// Event-driven invalidation, scoped to this server and directory. Token deltas
// do not trigger filesystem reads. A focus refresh repairs changes made offline.
function usePanelRefresh(directory: () => string | undefined) {
  const serverSDK=useServerSDK(), query=useQueryClient()
  createEffect(()=>{
    const server=serverSDK(), dir=directory()
    if(!dir)return
    let timer: ReturnType<typeof setTimeout> | undefined
    const refresh=()=>{
      if (timer !== undefined) return
      timer = setTimeout(() => {
        timer = undefined
        for(const name of ["moss-vcs","moss-files","moss-file-content"])void query.invalidateQueries({queryKey:[server.scope,name,dir]})
      }, 150)
    }
    const release=server.event.listen(event=>{
      const type:string=event.details.type
      if(type==="server.connected"){refresh();return}
      if(event.name!==dir)return
      if(["file.edited","file.watcher.updated","filesystem.changed","vcs.branch.updated","session.tool.completed"].includes(type)){refresh();return}
      if(event.details.type!=="message.part.updated")return
      const part=event.details.properties.part
      if(part.type==="tool"&&part.state.status==="completed"&&["edit","write","apply_patch","bash"].includes(part.tool))refresh()
    })
    const focus=()=>{if(!document.hidden)refresh()}
    window.addEventListener("focus",focus)
    onCleanup(()=>{if(timer !== undefined) clearTimeout(timer);release();window.removeEventListener("focus",focus)})
  })
}

function FilesPanel(props:{sessionID:string}) {
  const language=useLanguage(), sync=useServerSync(), sdk=useServerSDK()
  const dialog=useDialog()
  const [path,setPath]=createSignal("")
  const [view,setView]=createStore({filter:""})
  const directory=()=>sync().session.data.info[props.sessionID]?.directory
  createEffect(()=>{props.sessionID;sdk().scope;setPath("");setView("filter","")})
  usePanelRefresh(directory)
  const files=createQuery(()=>{
    const server=sdk(),dir=directory(),folder=path(),client=server.createClient({directory:dir,throwOnError:true})
    return {queryKey:[server.scope,"moss-files",dir,folder],enabled:!!dir,staleTime:0,queryFn:async()=> (await client.file.list({path:folder})).data??[]}
  })
  const changes=createQuery(()=>{
    const server=sdk(),dir=directory()
    const git=sync().data.project.some(project=>project.vcs==="git" && (dir===project.worktree || dir?.startsWith(project.worktree+"/")))
    return {queryKey:[server.scope,"moss-vcs",dir,"git"],enabled:!!dir&&git,staleTime:15_000,queryFn:async()=> (await server.api.vcs.diff({location:{directory:dir!},mode:"working"})).data??[]}
  })
  const changed=createMemo(()=>new Map((changes.data??[]).map(file=>[file.file,file])))
  const rows=createMemo(()=>(files.data??[]).filter(node=>node.name.toLowerCase().includes(view.filter.toLowerCase())).toSorted((a,b)=>a.type===b.type?a.name.localeCompare(b.name):a.type==="directory"?-1:1))
  const folder=(value:string)=>{setPath(value);setView("filter","")}
  const parent=()=>folder(path().split("/").filter(Boolean).slice(0,-1).join("/"))
  const open=(file:string)=>dialog.show(()=><FileReader directory={directory()!} owner={props.sessionID} files={(files.data??[]).filter(node=>node.type==="file").map(node=>({file:node.path,...changed().get(node.path)}))} initial={file} />)
  return <div id="filespanel">
    <div class="tools"><button class="chip" disabled={!path()} onClick={parent}><MossIcon name="folder" />{language.t("moss.panels.files.parent")}</button><button class="icon-btn" aria-label={language.t("moss.panels.files.refresh")} onClick={()=>void files.refetch()}><MossIcon name="replay" /></button></div>
    <nav class="moss-file-breadcrumbs" aria-label={language.t("moss.reader.folder")}><button type="button" onClick={()=>folder("")} title={directory()}><MossIcon name="folder" />{directory()?.split("/").at(-1)}</button><For each={path().split("/").filter(Boolean)}>{(name,index)=><><MossIcon name="chev" /><button type="button" onClick={()=>folder(path().split("/").filter(Boolean).slice(0,index()+1).join("/"))}>{name}</button></>}</For></nav>
    <label class="moss-file-filter"><MossIcon name="search" /><input aria-label={language.t("moss.reader.filterFolder")} placeholder={language.t("moss.reader.filterFolder")} value={view.filter} onInput={event=>setView("filter",event.currentTarget.value)} /></label>
    <Show when={files.isPending}><p class="mut">{language.t("common.loading")}</p></Show>
    <Show when={files.error}><p role="alert">{files.error?.message}</p></Show>
    <Show when={!files.isPending&&!files.error&&!files.data?.length}><p class="mut">{language.t("moss.panels.files.empty")}</p></Show>
    <Show when={!!files.data?.length&&!rows().length}><p class="mut moss-file-empty">{language.t("moss.reader.noMatches")}</p></Show>
    <div class="moss-folder-list"><For each={rows()}>{node=><button type="button" class="moss-file-row" classList={{ignored:node.ignored}} title={node.path} onClick={()=>node.type==="directory"?folder(node.path):open(node.path)}><MossIcon name={node.type==="directory"?"folder":"file"}/><span>{node.name}</span><Show when={changed().get(node.path)}>{diff=><span class="chg"><span class="pl">+{diff().additions}</span><span class="mi">−{diff().deletions}</span></span>}</Show><Show when={node.type==="directory"}><MossIcon name="chev" /></Show></button>}</For></div>
  </div>
}
