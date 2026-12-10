// wave-2 owner: session-board — header (.hd): real session title, real
// context-window chip (usage ring only when the model exposes a context limit),
// live status pill via data.ts mapSessionStatus, and the mock's side-panel
// segment (Session / Review / Context) driving useShellState().sidePanel so the
// shell updates aside.side.
//
// Anti-fake omissions (no reliable client-side source — omitted, not invented):
//   - session cost chip (fmtCost stays unused in this board)
//   - retry countdown number (retry state only surfaces the status label)

import { HaloOrb } from "@/components/halo/material"
import { ElapsedTime } from "../elapsed"
import { createMemo, Show } from "solid-js"
import { useSDK } from "@/context/sdk"
import { useSync } from "@/context/sync"
import { useServerSync } from "@/context/server-sync"
import { useLanguage } from "@/context/language"
import { useProviders } from "@/hooks/use-providers"
import { getSessionContext } from "@/components/session/session-context-metrics"
import { useSessionLayout } from "@/pages/session/session-layout"
import { sessionIdling, workingDescendant } from "./session-activity"
import { useShellState } from "../shell-state"
import { fmtTokens, mapSessionStatus, type SessionStatusInput, type TranslateFn } from "../data"

export function SessionHeader() {
  const { params } = useSessionLayout()
  const sdk = useSDK()
  const sync = useSync()
  const serverSync = useServerSync()
  const language = useLanguage()
  const shell = useShellState()
  const providers = useProviders(() => sdk().directory)
  const id = () => params.id
  const title = () => {
    const current = id()
    return current ? sync().session.get(current)?.title : undefined
  }
  const context = createMemo(() => {
    const current = id()
    if (!current) return undefined
    const messages = sync().data.message[current] ?? []
    return getSessionContext(messages, [...providers.all().values()])
  })
  const status = createMemo((): SessionStatusInput => {
    const current = id()
    const live = current ? sync().data.session_status[current] : undefined
    return live ?? { type: "idle" }
  })
  const run = createMemo(() => {
    const items = sync().data.message[id() ?? ""] ?? []
    const user = items.findLast(message => message.role === "user")
    if (!user) return undefined
    const answer = items.findLast(message => message.role === "assistant" && message.parentID === user.id)
    return { start: user.time.created, end: answer?.role === "assistant" ? answer.time.completed : undefined }
  })
  const mapped = createMemo(() => {
    const current = id()
    const store = sync().data
    if (current && (store.session_working(current) && sessionIdling(store.message[current] ?? [], store.part) || !store.session_working(current) && workingDescendant([...store.session, ...Object.values(serverSync().session.data.info).flatMap(info => info ? [info] : [])], current, id => store.session_working(id)))) {
      return { code: "waiting", label: language.t("moss.rail.dot.wait") }
    }
    return mapSessionStatus(status(), language.t as TranslateFn)
  })
  const chip = createMemo(() => {
    const ctx = context()
    if (!ctx || ctx.total <= 0) return undefined
    return { usage: ctx.usage, label: fmtTokens(ctx.total) }
  })
  if (import.meta.env.VITE_OPENCODE_HALO) {
    return (
      <header class="halo-thread-title">
        <h1 class="halo-reveal">{title()}</h1>
        <div class="halo-thread-status">
          <HaloOrb size={10} active={mapped().code === "working"} />
          <span classList={{ "halo-shiny": mapped().code === "working" }}>{run()?.end && mapped().code === "idle" ? language.t("halo.finished") : mapped().label}</span>
          <Show when={run()}>{(value) => <ElapsedTime start={value().start} end={value().end} live={!!id() && sync().data.session_working(id()!)} label={language.t("moss.activity.sessionElapsed")} />}</Show>
        </div>
      </header>
    )
  }
  return (
    <div class="hd">
      <h1>{title() ?? ""}</h1>
      <Show when={chip()}>
        {(chip) => (
          <span class="chip" role="img" aria-label={language.t("moss.session.header.usage")}>
            <Show when={chip().usage !== null}>
              <i
                class="ring"
                aria-hidden="true"
                style={{ background: `conic-gradient(var(--acc) ${chip().usage ?? 0}%, var(--g2) 0 100%)` }}
              />
            </Show>
            {chip().label}
          </span>
        )}
      </Show>
      <Show when={id()}>
        <span class="pill" data-code={mapped().code}>
          {mapped().label}
          <Show when={run()}>{value => <ElapsedTime start={value().start} end={value().end} live={!!id() && sync().data.session_working(id()!)} label={language.t("moss.activity.sessionElapsed")} />}</Show>
        </span>
      </Show>
      <nav class="seg" role="tablist">
        {/* Session is the page itself, so it renders as the disabled current tab. */}
        <button class="chip on" aria-current="page" disabled>
          {language.t("session.tab.session")}
        </button>
        <button
          classList={{ chip: true, on: shell.sidePanel() === "review" }}
          onClick={() => shell.setSidePanel("review")}
        >
          {language.t("moss.session.header.review")}
        </button>
        <button
          classList={{ chip: true, on: shell.sidePanel() === "context" }}
          onClick={() => shell.setSidePanel("context")}
        >
          {language.t("moss.session.header.context")}
        </button>
      </nav>
    </div>
  )
}
