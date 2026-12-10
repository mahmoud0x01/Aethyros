import { createEffect } from "solid-js"
import { createStore } from "solid-js/store"
import { useSessionLayout } from "@/pages/session/session-layout"
import { useSDK } from "@/context/sdk"
import { useServerSDK } from "@/context/server-sdk"
import { useSync } from "@/context/sync"
import { useServerSync } from "@/context/server-sync"
import { usePrompt, isPromptEqual } from "@/context/prompt"
import { useLanguage } from "@/context/language"
import { extractPromptFromParts } from "@/utils/prompt"
import { showToast } from "@/utils/toast"
import { workingDescendant } from "./session-activity"

export function createMessageActions() {
  const { params } = useSessionLayout()
  const sdk = useSDK()
  const server = useServerSDK()
  const sync = useSync()
  const serverSync = useServerSync()
  const prompt = usePrompt()
  const language = useLanguage()
  const owner = () => `${server().scope}:${sdk().directory}:${params.id}`
  const [state, setState] = createStore<{ pending?: symbol }>({})
  createEffect(() => { owner(); setState("pending", undefined) })
  const childrenWorking = () => !!params.id && workingDescendant([...sync().data.session, ...Object.values(serverSync().session.data.info).flatMap(info => info ? [info] : [])], params.id, id => sync().data.session_working(id))
  const run = async (messageID?: string, edit = false) => {
    const sessionID = params.id
    if (!sessionID || state.pending || childrenWorking()) return
    const key = owner(), token = Symbol(), target = sync(), client = sdk().api.session, draft = prompt.capture()
    const previous = draft.current().slice()
    const value = messageID ? extractPromptFromParts(target.data.part[messageID] ?? [], { directory: sdk().directory, attachmentName: language.t("common.attachment") }) : []
    setState("pending", token)
    try {
      if (target.data.session_working(sessionID)) await client.interrupt({ sessionID })
      if (messageID) await client.revert.stage({ sessionID, messageID })
      if (!messageID) await client.revert.clear({ sessionID })
      const session = target.session.get(sessionID)
      if (session) target.session.remember({ ...session, revert: messageID ? { messageID } : undefined })
      if (messageID && isPromptEqual(draft.current(), previous)) {
        if (edit) draft.set(value)
        if (!edit) draft.reset()
      }
      if (owner() === key && edit) document.querySelector<HTMLElement>('.sess-comp [contenteditable="true"]')?.focus()
    } catch (error) {
      if (owner() === key) showToast({ title: language.t("common.requestFailed"), description: error instanceof Error ? error.message : String(error) })
    } finally {
      if (state.pending === token) setState("pending", undefined)
    }
  }
  return { edit: (id: string) => run(id, true), revert: (id: string) => run(id), restore: () => run(), disabled: () => !!state.pending || childrenWorking(), childrenWorking }
}
