import { For, Show, createMemo, type JSX } from "solid-js"
import type { ToolPart } from "@opencode-ai/sdk/v2"
import { useLanguage } from "@/context/language"
import { Icon } from "@opencode-ai/ui/icon"
import { threadTool, workDuration } from "@opencode-ai/session-ui/thread-tool"

export function ThreadWork(props: {
  parts: ToolPart[]
  open: boolean
  busy: boolean
  onOpenChange: (open: boolean) => void
  onSizeChange?: () => void
  render: (part: ToolPart) => JSX.Element
}) {
  const language = useLanguage()
  const duration = createMemo(() =>
    language.t("ui.message.duration.seconds", { count: Math.round((workDuration(props.parts) ?? 0) / 1000) }),
  )
  return (
    <details class="w" open={props.open} onToggle={() => props.onSizeChange?.()}>
      <summary
        onClick={(event) => {
          event.preventDefault()
          props.onOpenChange(!props.open)
        }}
      >
        <b>{props.busy ? language.t("ui.thread.working") : language.t("ui.thread.worked", { duration: duration() })}</b>
        <span class="pill">{language.plural("ui.thread.steps", props.parts.length)}</span>
        <Icon name="chevron-down" size="small" class="chev" />
      </summary>
      <Show when={props.open}>
        <div class="steps">
          <For each={props.parts}>
            {(part) => {
              const info = createMemo(() => threadTool(part))
              return (
                <div class="st" classList={{ ok: info().done }} data-tool={part.tool}>
                  <Show when={!info().special} fallback={<div class="thread-special">{props.render(part)}</div>}>
                    <details class="thread-step-output">
                      <summary aria-label={language.t("ui.thread.details")}>
                        <span class="k">{language.t(`ui.thread.${info().kind}`)}</span>
                        <Show when={info().target}>
                          <code>{info().target}</code>
                        </Show>
                        <span class="thread-step-result">
                          {info().result ||
                            (info().done ? language.t("ui.thread.done") : language.t("ui.thread.working"))}
                        </span>
                      </summary>
                      {props.render(part)}
                    </details>
                    <Show when={info().diff.length}>
                      <div class="d" tabIndex={0}>
                        <For each={info().diff}>
                          {(line) => (
                            <div class={line.startsWith("+") ? "p" : "m"}>
                              <span class={line.startsWith("+") ? "plus" : "minus"}>{line[0]}</span>
                              {line.slice(1)}
                            </div>
                          )}
                        </For>
                      </div>
                    </Show>
                  </Show>
                </div>
              )
            }}
          </For>
        </div>
      </Show>
    </details>
  )
}
