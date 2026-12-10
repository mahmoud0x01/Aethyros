// wave-2 owner: session-board — moss composer (.inp) reusing session-ui's
// PromptInputV2 plus the page-level controller builders (`createPromptInputController`
// for controls, `usePromptInputV2Controller` for the v2 interaction state, and
// `createSessionComposerController` owned by session-board for todo dock timing).
// Command registration lives inside usePromptInputV2Controller — not re-invented.
//
// Anti-fake rule: placeholder text, attachments, agent/model/variant selections
// and submit state all come from real stores; no fake model names, chips or
// usage numbers. localhost web build ignores lsp/project info, so no lsp or
// project chips are rendered.
//
// Scoped styling and optional slots preserve the shared prompt behavior while
// matching the Moss composer controls and authored SVG icon system.

import { HaloOrb } from "@/components/halo/material"
import { HaloPromptActions } from "@/components/halo/prompt-controls"
import { For, Show } from "solid-js"
import type { JSX } from "solid-js"
import { ButtonV2 } from "@opencode-ai/ui/v2/button-v2"
import { MossIcon } from "../icon"
import { KeybindV2 } from "@opencode-ai/ui/v2/keybind-v2"
import { TooltipV2 } from "@opencode-ai/ui/v2/tooltip-v2"
import { useDialog } from "@opencode-ai/ui/context/dialog"
import { useLanguage } from "@/context/language"
import { useCommand } from "@/context/command"
import { useServerSync } from "@/context/server-sync"
import { ModelSelectorPopoverV2 } from "@/components/dialog-select-model"
import { SubagentModelSelectorPopover } from "@/components/dialog-select-subagent-model"
import { DialogSelectModelUnpaidV2 } from "@/components/dialog-select-model-unpaid-v2"
import { PromptInputV2 } from "@opencode-ai/session-ui/v2/prompt-input"
import { usePromptInputV2Controller, type PromptInputV2ComposerController } from "@/components/prompt-input-v2"
import { createPromptInputController } from "@/pages/session/composer"
import { useSessionLayout } from "@/pages/session/session-layout"
import type { FollowupQueueApi } from "./session-board"
import { createPromptEnhancement, EnhancementReview, EnhancementToggle } from "./prompt-enhancement"

// Scoped skin: only this board's .inp region. Targets the wrapper `<form>`
// and the contenteditable editor generically so it stays truthful even if the
// session-ui slot markup shifts; every selector is inert if a hook changes.
const SKIN = `
body.moss .sess-comp form { background: transparent; box-shadow: none; border: none; border-radius: 0; padding: 0; margin: 0; }
body.moss .sess-comp [contenteditable="true"], body.moss .sess-comp [role="textbox"] {
  background: transparent;
  color: var(--ink);
  font: 400 16px/1.55 var(--f);
  padding: 0 2px;
  min-height: 64px;
  max-height: min(32vh, 320px);
  overflow: auto;
  outline: none;
  caret-color: var(--acc);
}
`

export function SessionComposer(props: { followup: FollowupQueueApi }) {
  const language = useLanguage()
  const { params, sessionKey } = useSessionLayout()
  const serverSync = useServerSync()
  const controls = createPromptInputController({
    sessionKey,
    sessionID: () => params.id,
    queryOptions: serverSync().queryOptions,
  })
  const enhancement = createPromptEnhancement(controls, () => params.id)
  const controller:PromptInputV2ComposerController = usePromptInputV2Controller({
    get controls() {
      return controls()
    },
    get edit() {
      return props.followup.edit()
    },
    onEditLoaded: props.followup.clearEdit,
    shouldQueue: props.followup.queueEnabled,
    onQueue: props.followup.queue,
    beforeSubmit: () => enhancement.intercept(controller),
    textMetadata: enhancement.textMetadata,
  })
  return (
    <div class="inp sess-comp" classList={{ "halo-session-composer": import.meta.env.VITE_OPENCODE_HALO, "halo-glass": import.meta.env.VITE_OPENCODE_HALO }}>
      <style>{SKIN}</style>
      <EnhancementReview enhancement={enhancement} controller={controller} />
      <fieldset class="moss-composer-fields" disabled={!!enhancement.draft()} classList={{"is-enhancing":!!enhancement.draft()}}>
      <PromptInputV2
        disabled={!!enhancement.draft()}
        controller={controller}
        variantControlVisible={false}
        attachIcon={<MossIcon name="plus" />}
        agentIcon={<MossIcon name="bot" />}
        inlineControls={import.meta.env.VITE_OPENCODE_HALO ? {
          start: <HaloOrb size={26} active={controller.view.submit.stopping()} />,
          end: <HaloPromptActions controller={controller} />,
          placeholder: language.t("halo.prompt"),
        } : undefined}
        submitControl={
          <button
            type="button"
            class="send"
            data-action="prompt-submit"
            disabled={!controller.view.submit.stopping() && !controller.canSubmit()}
            aria-label={language.t(controller.view.submit.stopping() ? "ui.promptInput.stop" : "ui.promptInput.send")}
            onClick={() => (controller.view.submit.stopping() ? controller.stop() : controller.submit())}
          >
            <MossIcon name={controller.view.submit.stopping() ? "stop" : "up"} />
          </button>
        }
        modelControl={<><ModelRow controller={controller} /><EnhancementToggle enhancement={enhancement} /></>}
        variantControl={<VariantSeg controller={controller} />}
        modeControl={<ModeSeg controller={controller} />}
      />
      </fieldset>
    </div>
  )
}

function ModeSeg(props: { controller: PromptInputV2ComposerController }): JSX.Element {
  const language = useLanguage()
  return (
    <div class="seg" role="group" aria-label={language.t("ocv2.composer.mode")}>
      <button
        classList={{ chip: true, on: props.controller.state.mode === "normal" }}
        onClick={() => props.controller.dispatch({ type: "mode.normal" })}
      >
        {language.t("ocv2.composer.prompt")}
      </button>
      <button
        classList={{ chip: true, on: props.controller.state.mode === "shell" }}
        onClick={() => props.controller.dispatch({ type: "mode.shell" })}
      >
        {language.t("ocv2.composer.shell")}
      </button>
    </div>
  )
}

function variantKey(id: string) {
  switch (id) {
    case "default":
      return "ocv2.variant.default"
    case "minimal":
      return "ocv2.variant.minimal"
    case "low":
      return "ocv2.variant.low"
    case "medium":
      return "ocv2.variant.medium"
    case "high":
      return "ocv2.variant.high"
    case "xhigh":
      return "ocv2.variant.xhigh"
    case "max":
      return "ocv2.variant.max"
    default:
      return undefined satisfies string | undefined
  }
}

function VariantSeg(props: { controller: PromptInputV2ComposerController }): JSX.Element {
  const language = useLanguage()
  const variant = () => props.controller.view.variant
  const visible = () => !props.controller.model.loading && (variant()?.options().length ?? 0) > 1
  return (
    <Show when={visible()}>
      <div class="seg" role="group" aria-label={language.t("command.model.variant.cycle")}>
        <For each={variant()?.options()}>
          {(option) => {
            const key = variantKey(option.id)
            return (
              <button
                classList={{ chip: true, on: variant()?.current() === option.id }}
                onClick={() => {
                  props.controller.view.variant?.onSelect(option.id)
                  props.controller.restoreFocus()
                }}
              >
                {key ? language.t(key) : option.label}
              </button>
            )
          }}
        </For>
      </div>
    </Show>
  )
}

function ModelRow(props: { controller: PromptInputV2ComposerController }): JSX.Element {
  const dialog = useDialog()
  const language = useLanguage()
  const modelName = () => props.controller.model.selection.current()?.name ?? language.t("dialog.model.select.title")
  return (
    <>
      <Show when={!props.controller.model.loading} fallback={<span class="chip">{modelName()}</span>}>
        <Show
          when={props.controller.model.paid}
          fallback={
            <button
              class="chip"
              data-action="prompt-model-unpaid"
              onClick={() => dialog.show(() => <DialogSelectModelUnpaidV2 model={props.controller.model.selection} />)}
            >
              {modelName()}
              <MossIcon name="chev" class="select-chevron" />
            </button>
          }
        >
          <ModelSelectorPopoverV2
            model={props.controller.model.selection}
            trigger={(triggerProps) => (
              <ButtonV2 {...triggerProps} class="chip" data-action="prompt-model">
                {modelName()}
                <MossIcon name="chev" class="select-chevron" />
              </ButtonV2>
            )}
            onClose={() => props.controller.restoreFocus()}
          />
        </Show>
        <SubagentChip controller={props.controller} />
      </Show>
    </>
  )
}

function SubagentChip(props: { controller: PromptInputV2ComposerController }): JSX.Element {
  const language = useLanguage()
  const command = useCommand()
  const subagent = () => props.controller.model.subagent
  const summary = () => subagent()?.parsedSummary(props.controller.sessionID) ?? ""
  return (
    <Show when={!props.controller.model.loading && subagent()?.ready() && subagent()}>
      {(subagent) => (
        <TooltipV2
          placement="top"
          gutter={4}
          value={
            <>
              {language.t("command.subagent.model.choose")}
              <KeybindV2 keys={command.keybindParts("subagent.model.choose")} variant="neutral" />
            </>
          }
        >
          <SubagentModelSelectorPopover
            subagent={subagent()}
            sessionID={props.controller.sessionID}
            trigger={(triggerProps) => (
              <ButtonV2 {...triggerProps} class="chip" data-action="prompt-subagent-model">
                <MossIcon name="branch" />
                {language.t("moss.session.composer.sub", { name: summary() })}
              </ButtonV2>
            )}
            onClose={() => props.controller.restoreFocus()}
          />
        </TooltipV2>
      )}
    </Show>
  )
}
