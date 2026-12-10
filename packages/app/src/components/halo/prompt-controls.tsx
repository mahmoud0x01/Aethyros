import { useCommand, DEFAULT_PALETTE_KEYBIND, formatKeybind } from "@/context/command"
import { useLanguage } from "@/context/language"
import type { PromptInputV2Interaction } from "@opencode-ai/session-ui/v2/prompt-input/interaction"
import { HaloIcon, haloIcons } from "./material"

export function HaloPromptActions(props: { controller: PromptInputV2Interaction }) {
  const command = useCommand()
  const language = useLanguage()
  const stopping = () => props.controller.view.submit.stopping()
  return (
    <div class="halo-prompt-actions">
      <button type="button" class="halo-key" aria-label={language.t("halo.search")} onClick={() => command.trigger("command.palette")}>
        <kbd>{formatKeybind(DEFAULT_PALETTE_KEYBIND, language.t)}</kbd>
      </button>
      <button type="button" class="halo-send" data-action="prompt-submit" disabled={!stopping() && !props.controller.canSubmit()}
        aria-label={language.t(stopping() ? "ui.promptInput.stop" : "ui.promptInput.send")}
        onClick={() => (stopping() ? props.controller.stop() : props.controller.submit())}>
        <HaloIcon path={stopping() ? haloIcons.stop : haloIcons.arrow} />
      </button>
    </div>
  )
}
