import { createEffect, createMemo, For, on, onCleanup, onMount, Show } from "solid-js"
import { createStore } from "solid-js/store"
import { useSync } from "@/context/sync"
import { useServerSync } from "@/context/server-sync"
import { useLanguage } from "@/context/language"
import { useSessionLayout } from "@/pages/session/session-layout"
import { useData } from "@opencode-ai/session-ui/context/data"
import { AssistantCard, UserCard } from "./session-parts"
import { feedMessages, feedParts } from "./feed-model"
import { MossIcon } from "../icon"
import { ActionOrb } from "../orb"
import { QuestionDock } from "./session-docks"
import type { SessionComposerController } from "@/pages/session/composer/session-composer-state"
import { usePrompt } from "@/context/prompt"
import { taskSessionID } from "./activity-model"
import { createMessageActions } from "./message-actions"
import { workingDescendant } from "./session-activity"
import type { ToolPart } from "@opencode-ai/sdk/v2"

export function SessionFeed(props: { blocked?: boolean; composer?: SessionComposerController } = {}) {
  const { params } = useSessionLayout()
  const sync = useSync()
  const serverSync = useServerSync()
  const data = useData()
  const prompt = usePrompt()
  const continueRun = () => {
    if (!prompt.dirty()) {
      const text = language.t("moss.activity.continuePrompt")
      prompt.set([{ type: "text", content: text, start: 0, end: text.length }], text.length)
    }
    document.querySelector<HTMLElement>('.sess-comp [contenteditable="true"]')?.focus()
  }
  const language = useLanguage()
  const actions = createMessageActions()
  const reverted = () => params.id ? sync().session.get(params.id)?.revert?.messageID : undefined
  const messages = createMemo(() => {
    const rows = feedMessages(params.id ? (sync().data.message[params.id] ?? []) : [])
    const index = rows.findIndex(message => message.id === reverted())
    return index < 0 ? rows : rows.slice(0, index)
  })
  const source = createMemo(
    () => new Map((sync().data.session_message[params.id ?? ""] ?? []).map((message) => [message.id, message])),
  )
  const launches = createMemo(() => messages().flatMap((message) => sync().data.part[message.id] ?? [])
    .filter((part): part is ToolPart => part.type === "tool" && part.tool === "task" && "time" in part.state)
    .toSorted((a, b) => ("time" in a.state ? a.state.time.start : 0) - ("time" in b.state ? b.state.time.start : 0)))
  const nextLaunch = (part: ToolPart) => {
    const index = launches().findIndex((launch) => launch.id === part.id)
    if (index < 0) return undefined
    const next = launches().slice(index + 1).find((launch) => taskSessionID(launch) === taskSessionID(part))
    return next && "time" in next.state ? next.state.time.start : undefined
  }
  const working = () => !props.blocked && !!params.id && sync().data.session_working(params.id)
  const activeMessageID = () => {
    const last = messages().at(-1)
    return last?.role === "assistant" ? last.id : undefined
  }
  const execution = () => (params.id ? serverSync().session.data.session_execution[params.id] : undefined)
  const status = () => (params.id ? sync().data.session_status[params.id] : undefined)
  const retry = createMemo(() => {
    const value = status()
    return value?.type === "retry" ? value : undefined
  })
  const parent = () => (params.id ? sync().session.get(params.id)?.parentID : undefined)
  const [view, setView] = createStore({ follow: true, loading: false, historyError: false, now: Date.now() })
  const nextActions = createMemo(() => {
    if (working() || props.blocked || reverted()) return []
    const last = messages().at(-1)
    if (!last || last.role !== "assistant" || !last.time.completed || last.error || parent()) return []
    if (params.id && workingDescendant(Object.values(serverSync().session.data.info).flatMap(info => info ? [info] : []), params.id, id => sync().data.session_working(id))) return []
    const value = (sync().data.part[last.id] ?? []).flatMap(part => part.type === "text" ? [part.metadata?.["moss.nextActions"]] : []).findLast(Boolean)
    if (!value || typeof value !== "object" || !("messageID" in value) || value.messageID !== last.id || !("items" in value) || !Array.isArray(value.items)) return []
    return value.items.flatMap((item: unknown) => item && typeof item === "object" && "title" in item && "prompt" in item && typeof item.title === "string" && typeof item.prompt === "string" ? [{ title: item.title, prompt: item.prompt }] : []).slice(0, 2)
  })
  const sendAction = (text: string) => {
    if (prompt.dirty() || working() || props.blocked) return
    const owner = params.id
    const workspace = sync()
    prompt.set([{ type: "text", content: text, start: 0, end: text.length }], text.length)
    queueMicrotask(() => {
      if (params.id !== owner || sync() !== workspace || working() || props.blocked) return
      document.querySelector<HTMLFormElement>(".sess-comp form")?.requestSubmit()
    })
  }
  let viewport!: HTMLDivElement
  let content!: HTMLDivElement
  let frame: number | undefined
  let userUntil = 0
  let touchY = 0
  const scroll = () => {
    if (!view.follow || view.loading || frame !== undefined) return
    frame = requestAnimationFrame(() => {
      frame = undefined
      if (view.follow && !view.loading) viewport.scrollTop = viewport.scrollHeight
    })
  }
  const latest = () => {
    setView("follow", true)
    scroll()
  }
  createEffect(on(() => params.id, () => {
    setView({ follow: true, loading: false, historyError: false })
    scroll()
  }))
  createEffect(() => {
    if (status()?.type !== "retry" && execution()?.status !== "started") return
    setView("now", Date.now())
    const timer = window.setInterval(() => setView("now", Date.now()), 1000)
    onCleanup(() => clearInterval(timer))
  })
  onMount(() => {
    const observer = new ResizeObserver(scroll)
    observer.observe(content)
    onCleanup(() => observer.disconnect())
  })
  onCleanup(() => {
    if (frame !== undefined) cancelAnimationFrame(frame)
  })
  const older = async () => {
    const id = params.id
    const owner = sync()
    if (!id || view.loading) return
    const anchor = content.querySelector<HTMLElement>("[data-message-id]")
    const offset = anchor?.getBoundingClientRect().top
    const height = viewport.scrollHeight
    const top = viewport.scrollTop
    setView({ loading: true, follow: false, historyError: false })
    await owner.session.history.loadMore(id).catch(() => {
      if (params.id === id && sync() === owner) setView("historyError", true)
    }).finally(() => {
      if (params.id !== id || sync() !== owner) return
      requestAnimationFrame(() => {
        if (params.id !== id || sync() !== owner) return
        const current = anchor?.isConnected ? anchor.getBoundingClientRect().top : undefined
        viewport.scrollTop =
          current !== undefined && offset !== undefined
            ? viewport.scrollTop + current - offset
            : top + viewport.scrollHeight - height
        setView("loading", false)
      })
    })
  }
  return (
    <div class="feed-wrap">
      <div
        class="tl"
        ref={viewport}
        tabIndex={0}
        onWheel={(event) => {
          userUntil = performance.now() + 250
          if (event.deltaY < 0) setView("follow", false)
        }}
        onPointerDown={() => {
          userUntil = performance.now() + 1000
        }}
        onTouchStart={(event) => {
          touchY = event.touches[0]?.clientY ?? 0
        }}
        onTouchMove={(event) => {
          userUntil = performance.now() + 500
          if ((event.touches[0]?.clientY ?? 0) > touchY) setView("follow", false)
        }}
        onKeyDown={(event) => {
          if (["ArrowUp", "PageUp", "Home"].includes(event.key)) {
            userUntil = performance.now() + 300
            setView("follow", false)
          }
          if (event.key === "End") latest()
        }}
        onScroll={() => {
          if (view.loading || performance.now() > userUntil) return
          setView("follow", viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop < 80)
        }}
      >
        <div class="moss-feed-content" ref={content}>
          <Show when={reverted()}><div class="moss-revert-banner"><MossIcon name="replay" /><span>{language.t("moss.message.reverted")}</span><button type="button" class="chip" disabled={actions.disabled()} onClick={() => void actions.restore()}>{language.t("moss.message.restore")}</button></div></Show>
          <Show when={parent()}>
            {(id) => (
              <div class="agent-session-heading">
                <button onClick={() => data.navigateToSession?.(id())}>
                  <MossIcon name="chev" />
                  {language.t("moss.activity.backParent")}
                </button>
              </div>
            )}
          </Show>
          <Show when={params.id && sync().session.history.more(params.id)}>
            <button class="chip moss-load-older" disabled={view.loading} onClick={() => void older()}>
              {language.t(view.loading ? "moss.activity.loadingOlder" : "moss.activity.older")}
            </button>
          </Show>
          <Show when={view.historyError}><div class="inline-notice danger" role="alert">{language.t("moss.activity.historyError")}</div></Show>
          <For each={messages()}>
            {(message) => {
              const parts = () => feedParts(message, sync().data.part[message.id] ?? [], source().get(message.id))
              return (
                <Show
                  when={message.role === "user" ? message : undefined}
                  fallback={
                    <Show when={message.role === "assistant" ? message : undefined}>
                      {(assistant) => (
                        <AssistantCard
                          message={assistant()}
                          parts={parts()}
                          working={working()}
                          activeMessageID={activeMessageID()}
                          nextLaunch={nextLaunch}
                        />
                      )}
                    </Show>
                  }
                >
                  {(user) => <UserCard message={user()} parts={parts()} edit={() => void actions.edit(user().id)} revert={() => void actions.revert(user().id)} disabled={actions.disabled()} childrenWorking={actions.childrenWorking()} />}
                </Show>
              )
            }}
          </For>
          <Show when={nextActions().length}>
            <nav class="moss-next-actions" aria-label={language.t("moss.nextActions.label")}>
              <For each={nextActions()}>{item => <button type="button" disabled={prompt.dirty()} title={prompt.dirty() ? language.t("moss.nextActions.draft") : item.prompt} onClick={() => sendAction(item.prompt)}><MossIcon name="next" /><span>{item.title}</span><MossIcon name="up" class="moss-next-send" /></button>}</For>
            </nav>
          </Show>
          <Show when={retry()}>
            {(retry) => (
              <div class="event-note warning" role="status">
                <ActionOrb state="solving" label={language.t("moss.activity.running")} />
                <span>
                  {language.t("moss.activity.retry", {
                    attempt: retry().attempt,
                    seconds: Math.max(0, Math.ceil((retry().next - view.now) / 1000)),
                  })}
                  <Show when={retry().message}>{(message) => <> · {message()}</>}</Show>
                </span>
              </div>
            )}
          </Show>
          <Show when={execution()?.status === "interrupted" && !working()}>
            <div class="inline-notice">
              <MossIcon name="stop" />
              <div>
                <strong>{language.t("moss.activity.stoppedTitle")}</strong>
                <p>{language.t("moss.activity.stoppedDescription")}</p>
              </div>
              <button class="chip" onClick={continueRun}>{language.t("moss.activity.continue")}</button>
            </div>
          </Show>
          <Show when={props.composer}>{(composer) => <QuestionDock composer={composer()} />}</Show>
          <Show when={working()}>
            <div class="run-state moss-stream-status" role="status">
              <ActionOrb state="working" label={language.t("moss.chat.working")} />
              <strong>{language.t("moss.chat.working")}</strong>
              <Show when={execution()?.status === "started"}>
                <span class="elapsed">
                  {language.t("moss.activity.seconds", {
                    seconds: Math.max(0, Math.floor((view.now - (execution()?.at ?? view.now)) / 1000)),
                  })}
                </span>
              </Show>
            </div>
          </Show>
        </div>
      </div>
      <Show when={!view.follow}>
        <button class="jump-latest" onClick={latest}>
          <MossIcon name="chev" />
          {language.t("moss.activity.latest")}
        </button>
      </Show>
    </div>
  )
}
