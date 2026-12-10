import { useCommand, type CommandOption } from "@/context/command"
import { useLanguage } from "@/context/language"
import { useSettings } from "@/context/settings"
import { SUBAGENT_ROLES, useLocal, type ModelSelection, type SubagentModelSelection } from "@/context/local"
import { useDialog } from "@opencode-ai/ui/context/dialog"
import { getCursorPosition, setCursorPosition } from "@/components/prompt-input/editor-dom"
import { useSessionLayout } from "./session-layout"
import { createSessionOwnership } from "./session-ownership"

const SUBAGENT_ROLE_SET = new Set<string>([...SUBAGENT_ROLES])

const normalizeSubmodelRole = (value: unknown): string | undefined => {
  if (typeof value !== "string") return undefined
  const role = value.trim().toLowerCase()
  if (!role || role === "all") return undefined
  return SUBAGENT_ROLE_SET.has(role) ? role : undefined
}

const roleFromEditorText = (): string | undefined => {
  try {
    const editor = document.querySelector<HTMLElement>('[data-component="prompt-input"]')
    const text = editor?.textContent ?? ""
    const match = text.match(/\/submodel\s+([A-Za-z]+)/i)
    if (match?.[1]) return normalizeSubmodelRole(match[1])
  } catch {
    // Never break the dialog on parse failure.
  }
  return undefined
}

const withCategory = (category: string) => {
  return (option: Omit<CommandOption, "category">): CommandOption => ({
    ...option,
    category,
  })
}

export const useComposerCommands = (
  input: { model?: ModelSelection; subagent?: SubagentModelSelection; sessionID?: string } = {},
) => {
  const command = useCommand()
  const settings = useSettings()
  const dialog = useDialog()
  const language = useLanguage()
  const local = useLocal()
  const { params, sessionKey } = useSessionLayout()
  const sessionOwnership = createSessionOwnership(sessionKey)
  const model = input.model ?? local.model
  const subagent = input.subagent ?? local.subagentModel
  const sessionID = input.sessionID ?? params.id
  const modelCommand = withCategory(language.t("command.category.model"))
  const agentCommand = withCategory(language.t("command.category.agent"))

  const chooseModel = async () => {
    const owner = sessionOwnership.capture()
    const editor = document.querySelector<HTMLElement>('[data-component="prompt-input"]')
    const selection = window.getSelection()
    const cursor =
      editor && selection?.rangeCount && editor.contains(selection.anchorNode) ? getCursorPosition(editor) : null
    const restoreComposer = () => {
      // Kobalte restores focus during its teardown effect; defer past it so the
      // composer keeps focus and the caret returns to where the user left it.
      requestAnimationFrame(() => {
        const editor = document.querySelector<HTMLElement>('[data-component="prompt-input"]')
        if (!editor) return
        editor.focus()
        if (cursor !== null) setCursorPosition(editor, cursor)
      })
    }
    const { DialogSelectModel } = await import("@/components/dialog-select-model")
    owner.run(() => {
      void dialog.show(() => <DialogSelectModel model={model} />, restoreComposer)
    })
  }

  const chooseSubagentModel = async (initialRole?: string) => {
    if (settings.general.v2Design() && !initialRole && !roleFromEditorText()) {
      const trigger = document.querySelector<HTMLButtonElement>('[data-action="prompt-subagent-model"]')
      if (trigger) {
        trigger.click()
        return
      }
    }
    const owner = sessionOwnership.capture()
    const editor = document.querySelector<HTMLElement>('[data-component="prompt-input"]')
    const selection = window.getSelection()
    const cursor =
      editor && selection?.rangeCount && editor.contains(selection.anchorNode) ? getCursorPosition(editor) : null
    const restoreComposer = () => {
      // Kobalte restores focus during its teardown effect; defer past it so the
      // composer keeps focus and the caret returns to where the user left it.
      requestAnimationFrame(() => {
        const editor = document.querySelector<HTMLElement>('[data-component="prompt-input"]')
        if (!editor) return
        editor.focus()
        if (cursor !== null) setCursorPosition(editor, cursor)
      })
    }
    const { DialogSelectSubagentModel } = await import("@/components/dialog-select-subagent-model")
    const role = normalizeSubmodelRole(initialRole) ?? roleFromEditorText()
    owner.run(() => {
      void dialog.show(
        () => <DialogSelectSubagentModel subagent={subagent} sessionID={sessionID} initialRole={role} />,
        restoreComposer,
      )
    })
  }

  command.register("composer", () => [
    modelCommand({
      id: "model.choose",
      title: language.t("command.model.choose"),
      description: language.t("command.model.choose.description"),
      keybind: "mod+'",
      slash: "model",
      onSelect: chooseModel,
    }),
    modelCommand({
      id: "model.variant.cycle",
      title: language.t("command.model.variant.cycle"),
      description: language.t("command.model.variant.cycle.description"),
      keybind: "shift+mod+d",
      onSelect: () => model.variant.cycle(),
    }),
    agentCommand({
      id: "subagent.model.choose",
      title: language.t("command.subagent.model.choose"),
      description: language.t("command.subagent.model.choose.description"),
      keybind: "f3",
      slash: "submodel",
      onSelect: () => void chooseSubagentModel(),
    }),
    agentCommand({
      id: "agent.cycle",
      title: language.t("command.agent.cycle"),
      description: language.t("command.agent.cycle.description"),
      keybind: "mod+.",
      slash: "agent",
      disabled: !local.agent.visible(),
      onSelect: () => local.agent.move(1),
    }),
    agentCommand({
      id: "agent.cycle.reverse",
      title: language.t("command.agent.cycle.reverse"),
      description: language.t("command.agent.cycle.reverse.description"),
      keybind: "shift+mod+.",
      disabled: !local.agent.visible(),
      onSelect: () => local.agent.move(-1),
    }),
  ])
}
