import { HaloIcon, HaloOrb, haloIcons } from "@/components/halo/material"
import { createEffect, createMemo, For, Match, onCleanup, onMount, Show, Switch } from "solid-js"
import type { AssistantMessage, ReasoningPart, TextPart, ToolPart, UserMessage } from "@opencode-ai/sdk/v2"
import { Part } from "@opencode-ai/session-ui/message-part"
import { Markdown } from "@opencode-ai/session-ui/markdown"
import { readPartText } from "@opencode-ai/session-ui/message-part-text"
import { useData } from "@opencode-ai/session-ui/context/data"
import { useLanguage } from "@/context/language"
import { useSettings } from "@/context/settings"
import { useSync } from "@/context/sync"
import { useServerSync } from "@/context/server-sync"
import { useShellState } from "../shell-state"
import { MossIcon } from "../icon"
import { ElapsedTime } from "../elapsed"
import { ActionOrb } from "../orb"
import { LiveBuffer } from "../live-buffer"
import {
  elapsedSeconds,
  partActive,
  taskModel,
  taskMessages,
  taskChildActive,
  taskCancelled,
  taskSessionID,
  toolOutput,
  toolPresentation,
  toolTarget,
} from "./activity-model"
import { createStore } from "solid-js/store"
import { contextGroups } from "./feed-model"
import { DiffStrip } from "./panels-diff"

type MessagePart = import("@opencode-ai/sdk/v2").Part
const isText = (part: MessagePart): part is TextPart => part.type === "text"

export function UserCard(props: { message: UserMessage; parts: MessagePart[]; edit?: () => void; revert?: () => void; disabled?: boolean; childrenWorking?: boolean }) {
  const language = useLanguage()
  const sync = useSync()
  const text = () =>
    props.parts
      .filter(isText)
      .map((part) => readPartText(sync().data.part_text_accum_delta, part))
      .join("\n")
  const stamp = () =>
    new Intl.DateTimeFormat(language.intl(), { hour: "2-digit", minute: "2-digit" }).format(
      new Date(props.message.time.created),
    )
  return (
    <article class="user" data-message-id={props.message.id}>
      <div class="moss-user-text">{text()}</div>
      <Show when={props.parts.find(part=>part.type==="text" && part.metadata?.["moss.enhancement"])}>{part=>{
        const value=()=>(part() as TextPart).metadata?.["moss.enhancement"]
        const original=()=>{const item=value();return item&&typeof item==="object"&&"original" in item&&typeof item.original==="string"?item.original:undefined}
        return <Show when={original()}><details class="moss-user-original"><summary>{language.t("moss.enhance.showOriginal")}</summary><pre>{original()}</pre></details></Show>
      }}</Show>
      <For each={props.parts.filter((part) => part.type === "file")}>
        {(part) => <Part part={part} message={props.message} />}
      </For>
      <footer class="acts moss-user-footer">
        <div class="moss-user-meta">
        <Show when={props.message.agent}>
          <span>{props.message.agent}</span>
        </Show>
        <Show when={props.message.model?.modelID}>
          <span>{props.message.model.modelID}</span>
        </Show>
        <span>{stamp()}</span>
        </div>
        <div class="moss-user-actions" role="group" aria-label={language.t("moss.message.actions")}>
        <Show when={props.edit}><button type="button" class="moss-message-action" disabled={props.disabled} title={props.childrenWorking ? language.t("moss.message.childrenWorking") : undefined} onClick={props.edit}><MossIcon name="edit" />{language.t("moss.message.edit")}</button></Show>
        <Show when={props.revert}><button type="button" class="moss-message-action" disabled={props.disabled} title={props.childrenWorking ? language.t("moss.message.childrenWorking") : undefined} onClick={props.revert}><MossIcon name="replay" />{language.t("moss.message.revert")}</button></Show>
        </div>
      </footer>
    </article>
  )
}

export function AssistantCard(props: {
  message: AssistantMessage
  parts: MessagePart[]
  activeMessageID?: string
  working: boolean
  nextLaunch: (part: ToolPart) => number | undefined
}) {
  const settings = useSettings()
  const sync = useSync()
  const language = useLanguage()
  const shell = useShellState()
  const live = (part: MessagePart) => partActive(part, props.message, props.activeMessageID, props.working)
  const text = () =>
    props.parts
      .filter(isText)
      .map((part) => readPartText(sync().data.part_text_accum_delta, part))
      .join("\n\n")
  const groups = createMemo(() => import.meta.env.VITE_OPENCODE_HALO ? props.parts.map((part) => [part]) : contextGroups(props.parts))
  const renderPart = (part: MessagePart, index: () => number) => (
    <>
            <Show
              when={
                part.type === "tool" &&
                part.tool === "task" &&
                !(props.parts[index() - 1]?.type === "tool" && (props.parts[index() - 1] as ToolPart).tool === "task")
              }
            >
              <div class="delegation-head">
                <MossIcon name="branch" />
                {language.t("moss.activity.delegated")}
              </div>
            </Show>
            <Switch>
              <Match when={part.type === "reasoning" && settings.general.showReasoningSummaries()}>
                <ReasoningCard part={part as ReasoningPart} messageID={props.message.id} live={live(part)} />
              </Match>
              <Match when={part.type === "text" && readPartText(sync().data.part_text_accum_delta, part as TextPart)}>
                <article
                  class="assistant-copy moss-native-part"
                  data-message-id={props.message.id}
                  data-part-id={part.id}
                  data-part-type="text"
                >
                  <Show when={live(part)}>
                    <div class="composing-label">
                      <ActionOrb state="composing" label={language.t("moss.activity.writing")} />
                      <span>{language.t("moss.activity.writing")}</span>
                    </div>
                  </Show>
                  <Part part={part} message={props.message} useV2Actions />
                </article>
              </Match>
              <Match when={part.type === "tool" && !["todowrite", "todoread"].includes((part as ToolPart).tool)}>
                <Show
                  when={(part as ToolPart).tool === "task"}
                  fallback={<ToolCard part={part as ToolPart} message={props.message} live={live(part)} />}
                >
                  <TaskCard part={part as ToolPart} message={props.message} live={live(part)} nextStart={props.nextLaunch(part as ToolPart)} />
                </Show>
              </Match>
              <Match when={part.type === "compaction"}>
                <div class="compact-note" data-part-id={part.id}>
                  <MossIcon name="layers" />
                  {language.t("moss.activity.compacted")}
                </div>
              </Match>
              <Match when={!["text", "reasoning", "tool", "compaction"].includes(part.type)}>
                <Part part={part} message={props.message} useV2Actions />
              </Match>
            </Switch>
          </>
  )
  return (
    <>
      <For each={groups().map((group) => group[0].id)}>
        {(id) => {
          const group = createMemo(() => groups().find((group) => group[0].id === id) ?? [])
          const first = () => group()[0]
          const running = () => group().some(live)
          const failed = () => group().some((part) => part.type === "tool" && part.state.status === "error")
          const [view, setView] = createStore({ open: false })
          return <Show when={first()}>{first => <Show when={!import.meta.env.VITE_OPENCODE_HALO && first().type === "tool" && !["task", "todowrite", "todoread"].includes((first() as ToolPart).tool)} fallback={renderPart(first(), () => props.parts.indexOf(first()))}>
            <details class="activity-group" open={view.open} onToggle={event => setView("open", event.currentTarget.open)} data-context-group={id}>
              <summary class="group-heading">
                <MossIcon name={running() ? "clock" : "check"} />
                <strong>{language.plural("moss.activity.toolGroup", group().length, { count: group().length })}</strong>
                <Show when={running()}><span class="meta">{language.t("moss.activity.running")}</span></Show>
                <Show when={failed()}><MossIcon name="alert" /></Show>
                <MossIcon name="chev" class="chev" />
              </summary>
              <Show when={view.open}><For each={group()}>{(part) => renderPart(part, () => props.parts.indexOf(part))}</For></Show>
            </details>
          </Show>}</Show>
        }}
      </For>
      <Show when={props.message.time.completed && text()}>
        <div class="assistant-footer" data-message-footer={props.message.id}>
          <button
            class="icon-btn"
            aria-label={language.t("moss.activity.copyResponse")}
            onClick={() => void navigator.clipboard.writeText(text())}
          >
            <MossIcon name="copy" />
          </button>
          <button class="report-link" onClick={() => shell.setSidePanel("review")}>
            {language.t("moss.activity.review")}
            <MossIcon name="link" />
          </button>
          <span>
            {language.t("moss.activity.tokens", { count: props.message.tokens.output.toLocaleString(language.intl()) })}{" "}
            · ${props.message.cost.toFixed(2)}
            <Show when={elapsedSeconds(props.message.time.created, props.message.time.completed!) !== undefined}>
              {" "}
              ·{" "}
              {language.t("moss.activity.seconds", {
                seconds: elapsedSeconds(props.message.time.created, props.message.time.completed!) ?? 0,
              })}
            </Show>
          </span>
        </div>
      </Show>
      <Show when={props.message.error}>
        <div class="inline-notice danger">
          <MossIcon name={props.message.error?.name === "MessageAbortedError" ? "stop" : "alert"} />
          <div>
            {typeof props.message.error?.data.message === "string"
              ? props.message.error.data.message
              : props.message.error?.name}
          </div>
        </div>
      </Show>
    </>
  )
}

function ReasoningCard(props: { part: ReasoningPart; messageID: string; live: boolean }) {
  const sync = useSync()
  const language = useLanguage()
  const [view, setView] = createStore({ open: true })
  const text = () => readPartText(sync().data.part_text_accum_delta, props.part)
  const duration = () =>
    props.part.time.end === undefined ? undefined : elapsedSeconds(props.part.time.start, props.part.time.end)
  return (
    <Show when={text()}>
      <details
        class="thinking moss-reasoning"
        classList={{ "is-live": props.live }}
        open={view.open}
        onToggle={event => setView("open", event.currentTarget.open)}
        data-part-id={props.part.id}
        data-part-type="reasoning"
        data-message-id={props.messageID}
      >
        <summary>
          <Show when={props.live} fallback={<MossIcon name="brain" />}>
            <ActionOrb state="breathing" size={64} label={language.t("moss.chat.thinking")} />
          </Show>
          <strong>
            {props.live
              ? language.t("moss.chat.thinking")
              : duration() !== undefined
                ? language.t("moss.activity.thought", { seconds: duration()! })
                : language.t("moss.chat.reasoning")}
          </strong>
          <span class="meta">
            {language.t(props.live ? "moss.activity.liveSummary" : view.open ? "moss.activity.collapseSummary" : "moss.activity.expandSummary")}
          </span>
          <MossIcon name="chev" class="chev" />
        </summary>
        <div class="thinking-body">
          <LiveBuffer active={props.live && view.open} label={language.t("moss.activity.thinkingOutput")}>
            <Markdown text={text()} streaming={props.live} cacheKey={props.part.id} />
          </LiveBuffer>
        </div>
        <div class="thinking-foot">{language.t("moss.activity.reasoningSummary")}</div>
      </details>
    </Show>
  )
}

function ToolCard(props: { part: ToolPart; message: AssistantMessage; live: boolean }) {
  const language = useLanguage()
  const [view, setView] = createStore({ open: false })
  const presentation = () => toolPresentation(props.part.tool)
  const title = () => {
    if (import.meta.env.VITE_OPENCODE_HALO) {
      const current = props.part.state
      if ("title" in current && current.title) return current.title
      if (typeof current.input.description === "string" && current.input.description) return current.input.description
    }
    const tool = props.part.tool
    if (["bash", "shell", "terminal"].includes(tool)) return language.t("ui.tool.shell")
    if (tool === "read") return language.t("ui.tool.read")
    if (["grep", "glob", "search"].includes(tool)) return language.t("moss.activity.search")
    if (["edit", "apply_patch", "patch"].includes(tool)) return language.t("moss.activity.edit")
    if (tool === "write") return language.t("moss.activity.write")
    if (tool === "list") return language.t("ui.tool.list")
    if (tool === "consultant_disposition") return language.t("ui.tool.consultant.reconciliation")
    return tool
  }
  const state = () => props.part.state
  const target = () => {
    const value = toolTarget(props.part)
    if (import.meta.env.VITE_OPENCODE_HALO && value === title()) return undefined
    return value
  }
  const output = () => toolOutput(props.part)
  const duration = () => {
    const value = state()
    return "time" in value && "end" in value.time ? elapsedSeconds(value.time.start, value.time.end) : undefined
  }
  const status = () =>
    state().status === "completed"
      ? "moss.activity.completed"
      : state().status === "error"
        ? taskCancelled(props.part) ? "moss.activity.stopped" : "moss.activity.failed"
        : props.live
          ? "moss.activity.running"
          : "moss.activity.inactive"
  const patch = () => {
    const value = state()
    const metadata = "metadata" in value ? value.metadata : undefined
    const diff = metadata?.filediff
    return diff && typeof diff === "object" && "patch" in diff && typeof diff.patch === "string"
      ? diff.patch
      : undefined
  }
  return (
    <details
      class="tool moss-tool-part"
      open={view.open}
      onToggle={event => setView("open", event.currentTarget.open)}
      data-message-id={props.message.id}
      data-part-id={props.part.id}
      data-part-type="tool"
      data-tool={props.part.tool}
      data-tool-status={state().status}
    >
      <summary class="tool-head">
        <Show when={import.meta.env.VITE_OPENCODE_HALO}>
          <span class="halo-step-dot" aria-hidden="true">
            <Show when={state().status === "completed"}><HaloIcon path={haloIcons.check} /></Show>
            <Show when={props.live}><HaloOrb size={14} active /></Show>
            <Show when={state().status === "error"}><MossIcon name="alert" /></Show>
          </span>
        </Show>
        <Show when={!import.meta.env.VITE_OPENCODE_HALO}>
          <Show when={props.live} fallback={<MossIcon name={presentation().icon} />}>
            <ActionOrb state={presentation().orb} label={language.t("moss.activity.running")} />
          </Show>
        </Show>
        <span class="tool-label">{title()}</span>
        <span class="tool-target" classList={{ "halo-shiny": import.meta.env.VITE_OPENCODE_HALO && props.live }} title={target()}>
          <Show when={import.meta.env.VITE_OPENCODE_HALO}>{props.part.tool}<Show when={target()}> · </Show></Show>{target()}
        </span>
        <span class="tool-tail" classList={{ danger: state().status === "error", success: props.live }}>
          <MossIcon name={state().status === "error" ? "alert" : state().status === "completed" ? "check" : "clock"} />
          <span>
            {duration() === undefined
              ? language.t(status())
              : language.t("moss.activity.seconds", { seconds: duration()! })}
          </span>
        </span>
        <MossIcon name="chev" class="chev" />
      </summary>
      <Show when={view.open}><div class="tool-body">
        <div class="body-label">{language.t("moss.activity.input")}</div>
        <pre>{JSON.stringify(state().input, null, 2)}</pre>
        <Show when={patch()}>{(value) => <DiffStrip patch={value()} />}</Show>
        <Show
          when={
            props.part.tool === "consultant_disposition" || ["edit", "write", "apply_patch"].includes(props.part.tool)
          }
        >
          <div class="moss-native-part moss-tool-rich">
            <Part part={props.part} message={props.message} defaultOpen deferToolContent={false} useV2Actions />
          </div>
        </Show>
        <Show when={output()}>
          <div class="tool-output-heading">
            <span class="body-label">
              {language.t(props.live ? "moss.activity.liveOutput" : "moss.activity.output")}
            </span>
            <button
              class="icon-btn"
              aria-label={language.t("moss.activity.copy")}
              onClick={() => void navigator.clipboard.writeText(output())}
            >
              <MossIcon name="copy" />
            </button>
          </div>
          <pre classList={{ failed: state().status === "error" }}>{output()}</pre>
        </Show>
        <div class="output-state">
          <MossIcon name={state().status === "error" ? "alert" : state().status === "completed" ? "check" : "clock"} />
          {language.t(
            props.live
              ? "moss.activity.liveOutputHint"
              : state().status === "completed"
                ? "moss.activity.fullOutputHint"
                : state().status === "error"
                  ? "moss.activity.preservedOutput"
                  : "moss.activity.inactive",
          )}
        </div>
        <Show
          when={
            state().status === "completed"
              ? (state() as import("@opencode-ai/sdk/v2").ToolStateCompleted).attachments
              : undefined
          }
        >
          {(files) => <For each={files()}>{(file) => <Part part={file} message={props.message} />}</For>}
        </Show>
      </div></Show>
    </details>
  )
}

function TaskCard(props: { part: ToolPart; message: AssistantMessage; live: boolean; nextStart?: number }) {
  const data = useData()
  const server = useServerSync()
  const language = useLanguage()
  const [view, setView] = createStore({ open: false, visible: false })
  let card!: HTMLDetailsElement
  onMount(() => {
    const observer = new IntersectionObserver(([entry]) => setView("visible", entry.isIntersecting))
    observer.observe(card)
    onCleanup(() => observer.disconnect())
  })
  const state = () => props.part.state
  const metadata = () =>
    "metadata" in state() ? (state() as Exclude<ToolPart["state"], { status: "pending" }>).metadata : undefined
  const id = () => taskSessionID(props.part)
  const child = () => (id() ? server().session.data.info[id()!] ?? data.store.session.find((session) => session.id === id()) : undefined)
  const owned = () => {
    const value = child()?.metadata?.["moss.taskOwner"]
    return !!value && typeof value === "object" && "messageID" in value && value.messageID === props.message.id &&
      "callID" in value && value.callID === props.part.callID
  }
  const messages = createMemo(() => taskMessages(props.part, id() ? (data.store.message[id()!] ?? []) : [], props.nextStart, data.store.part, owned()))
  const childActive = () => (owned() && props.nextStart === undefined &&
    !!id() && ["busy", "retry"].includes(data.store.session_status[id()!]?.type)) || taskChildActive(props.part, messages(),
    id() ? data.store.message[id()!]?.at(-1)?.id : undefined,
    !!id() && ["busy", "retry"].includes(data.store.session_status[id()!]?.type), props.nextStart)
  const live = () => childActive() || props.live
  const childStatus = () => id() ? data.store.session_status[id()!] : undefined
  const retry = () => { const value = childStatus(); return value?.type === "retry" ? value : undefined }
  const model = () => taskModel(props.part, messages())
  const failedChild = () => {
    const latest = messages().findLast((message) => message.role === "assistant")
    return latest?.role === "assistant" && latest.error ? latest : undefined
  }
  const outcome = () => {
    if (live()) return "moss.activity.running"
    const failed = failedChild()
    if (taskCancelled(props.part) || (failed?.role === "assistant" && failed.error?.name === "MessageAbortedError")) return "moss.activity.stopped"
    if (state().status === "error" || failed) return "moss.activity.failed"
    if (state().status === "completed" && metadata()?.background !== true) return "moss.activity.completed"
    return "moss.activity.inactive"
  }
  const taskEnd = () => {
    if (metadata()?.background === true) return messages().findLast(message => message.role === "assistant")?.time.completed
    const value = state()
    return "time" in value && "end" in value.time ? value.time.end : undefined
  }
  const role = () =>
    typeof state().input.subagent_type === "string"
      ? String(state().input.subagent_type)
      : (child()?.agent ?? props.part.tool)
  const output = () => toolOutput(props.part)
  const report = () => {
    const gate = metadata()?.consultantGate
    return gate && typeof gate === "object" && "report" in gate ? gate.report : undefined
  }
  const reportText = () => {
    if (typeof report() === "string") return String(report())
    if (metadata()?.background === true && !live()) {
      const answer = messages().findLast((message) => message.role === "assistant")
      const text = answer?.role === "assistant" && answer.time.completed && !answer.error
        ? (data.store.part[answer.id] ?? [])
            .flatMap((part) =>
              part.type === "text" ? [readPartText(data.store.part_text_accum_delta ?? {}, part)] : [],
            )
            .join("\n\n")
        : ""
      return text
    }
    return metadata()?.background === true ? "" : output()
  }
  const latest = createMemo(() =>
    messages()
      .filter((message) => message.role === "assistant")
      .slice(-20)
      .flatMap((message) => data.store.part[message.id] ?? [])
      .slice(-40),
  )
  const flow = createMemo(() => latest().filter(part => part.type === "tool" ||
    ((part.type === "text" || part.type === "reasoning") && readPartText(data.store.part_text_accum_delta ?? {}, part).trim())))
  const preview = createMemo(() =>
    latest()
      .flatMap((part) =>
        part.type === "text" || part.type === "reasoning"
          ? [{ id: part.id, text: readPartText(data.store.part_text_accum_delta ?? {}, part) }]
          : [],
      )
      .filter((part) => part.text)
      .at(-1),
  )
  const verdict = () => {
    const value = metadata()?.consultantVerdict
    return value === "PROCEED" || value === "PROCEED_WITH_CHANGES" || value === "BLOCK" ? value : undefined
  }
  createEffect(() => {
    const current = id()
    const ongoing = state().status === "pending" || state().status === "running" || metadata()?.background === true
    if (!current || (!ongoing && !(view.open && view.visible))) return
    const release = data.watchSession?.(current)
    if (release) onCleanup(release)
  })
  return (
    <details
      ref={card}
      class="agent moss-tool-part"
      open={view.open}
      onToggle={(event) => setView("open", event.currentTarget.open)}
      data-part-id={props.part.id}
      data-message-id={props.message.id}
      data-part-type="tool"
      data-tool="task"
    >
      <summary class="agent-head">
        <span class="agent-avatar">
          <Show
            when={live()}
            fallback={<MossIcon name={role() === "reviewer" || role() === "consultant" ? "shield" : "branch"} />}
          >
            <ActionOrb state={childActive() ? "weaving" : "connecting"} label={language.t("moss.activity.running")} />
          </Show>
        </span>
        <span class="agent-title">
          <strong>{role()}</strong>
          <small>{toolTarget(props.part)}</small>
        </span>
        <span class="state-tag" classList={{ danger: outcome() === "moss.activity.failed" }}>
          <MossIcon name={outcome() === "moss.activity.completed" ? "check" : outcome() === "moss.activity.failed" ? "alert" : outcome() === "moss.activity.stopped" ? "stop" : "clock"} />
          {language.t(retry() ? "moss.activity.retrying" : outcome())}
        </span>
        <MossIcon name="chev" class="chev" />
      </summary>
      <div class="agent-model">
        <Show when={retry()}>{value => <span class="danger" role="status">{value().message}</span>}</Show>
        <Show when={live() && !preview()}><span>{language.t(id() ? "moss.activity.waitingResponse" : "moss.activity.preparing")}</span></Show>
        <Show when={model()}>
          {(value) => (
            <span>
              {language.t("moss.activity.model")} <code title={value().providerID}>{value().modelID}</code>
            </span>
          )}
        </Show>
        <Show when={messages().length}>
          <span>
            {language.t("moss.activity.tools", {
              count: messages()
                .flatMap((message) => data.store.part[message.id] ?? [])
                .filter((part) => part.type === "tool").length,
            })}
          </span>
        </Show>
        <span>{language.t("moss.activity.parent", { name: props.message.agent })}</span>
        <Show when={"time" in state() ? (state() as Exclude<ToolPart["state"], {status:"pending"}>).time : undefined}>{time => <ElapsedTime start={time().start} end={taskEnd()} live={live()} label={language.t("moss.activity.agentElapsed")} />}</Show>
      </div>
      <div class="agent-body">
        <Show when={live()}>
          <div class="agent-live moss-agent-buffer">
            <LiveBuffer active={live() && view.open} label={language.t("moss.activity.agentOutput")}>
              <Show when={flow().length} fallback={<p>{language.t("moss.activity.waitingOutput")}</p>}>
              <For each={flow().map(part => part.id)}>{partID => {
                const part = () => flow().find(item => item.id === partID)!
                return <Switch>
                  <Match when={part().type === "text" || part().type === "reasoning"}>
                    <div class="moss-agent-stream-text" data-child-part-id={partID}>
                      <Markdown text={readPartText(data.store.part_text_accum_delta ?? {}, part() as TextPart | ReasoningPart)} streaming={live()} cacheKey={partID} />
                    </div>
                  </Match>
                  <Match when={part().type === "tool"}>
                    <ul class="agent-log"><For each={[part() as ToolPart]}>{part => (
                <li>
                  <MossIcon name={toolPresentation(part.tool).icon} />
                  <span>
                    {part.tool} · {toolTarget(part)}
                  </span>
                  <span class="agent-log-state">
                    {language.t(
                      part.state.status === "completed"
                        ? "moss.activity.completed"
                        : part.state.status === "error"
                          ? "moss.activity.failed"
                          : "moss.activity.running",
                    )}
                  </span>
                </li>
                    )}</For></ul>
                  </Match>
                </Switch>
              }}</For>
              </Show>
            </LiveBuffer>
          </div>
        </Show>
        <Show when={verdict()}>
          {(value) => (
            <div class="report-status" data-verdict={value()}>
              {value()}
            </div>
          )}
        </Show>
        <Show when={metadata()?.consultantSameModel === true}>
          <div class="warnstrip">{language.t("ui.tool.consultant.sameModel")}</div>
        </Show>
        <Show when={!live() && reportText()}>
          <section class="report">
            <h3>{language.t("moss.activity.report")}</h3>
            <Markdown text={reportText()} cacheKey={`${props.part.id}:report`} />
          </section>
        </Show>
        <Show when={state().status === "error"}>
          <pre class="failed">{output()}</pre>
        </Show>
        <div class="agent-actions">
          <Show when={id()}>
            {(current) => (
              <a
                class="report-link"
                href={data.sessionHref?.(current())}
                onClick={(event) => {
                  if (!data.navigateToSession || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey)
                    return
                  event.preventDefault()
                  data.navigateToSession(current())
                }}
              >
                <MossIcon name="link" />
                {language.t("moss.activity.openAgent")}
              </a>
            )}
          </Show>
          <button
            class="report-link"
            onClick={() =>
              void navigator.clipboard.writeText(reportText() || String(state().input.prompt ?? toolTarget(props.part)))
            }
          >
            <MossIcon name="copy" />
            {language.t(reportText() ? "moss.activity.copyReport" : "moss.activity.copyTask")}
          </button>
        </div>
      </div>
    </details>
  )
}
