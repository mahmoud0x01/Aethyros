// wave-2 owner: session-board — top board for the moss session screen.
// Composition (mock vocabulary, no wrappers of its own):
//   .hd (session-header) + .tl (session-feed) + .comp { #dockstk + .inp + .st }
//
// State wiring:
//   - working state: sync().data.session_working (single source, already streamed)
//   - todo dock open/close timing: createSessionComposerController (page-owned
//     todoState logic, reused not re-invented)
//   - queued follow-ups: the same persisted store pattern as pages/session.tsx
//     (Persist.serverWorkspace "followup.v1", sendFollowupDraft), scoped to this
//     board; the legacy page owns its own instance
//
// Anti-fake omissions: no simulated activity loop, no simulated usage meter,
// no invented retry countdown — elements only render from real server state.

import { createEffect } from "solid-js"
import { createStore } from "solid-js/store"
import { useMutation } from "@tanstack/solid-query"
import type { FollowupDraft } from "@/components/prompt-input/submit"
import { sendFollowupDraft } from "@/components/prompt-input/submit"
import { Identifier } from "@/utils/id"
import { Persist, persisted } from "@/utils/persist"
import { showToast } from "@/utils/toast"
import { useSDK } from "@/context/sdk"
import { useSync } from "@/context/sync"
import { useLanguage } from "@/context/language"
import { useSettings } from "@/context/settings"
import { useServerSDK } from "@/context/server-sdk"
import { useServerSync } from "@/context/server-sync"
import { useSessionLayout } from "@/pages/session/session-layout"
import { createSessionComposerController, type SessionComposerController } from "@/pages/session/composer/session-composer-state"
import { SessionHeader } from "./session-header"
import { SessionFeed } from "./session-feed"
import { SessionComposer } from "./session-composer"
import { SessionDocks } from "./session-docks"
import { sessionIdling, sessionWaitingForTask, workingDescendant } from "./session-activity"

// Mock dockstack geometry: stack above the composer with its own scroll.
const DOCK_STACK_STYLE = {
  display: "flex",
  "flex-direction": "column",
  gap: "10px",
  "min-height": "0",
  "max-height": "min(40vh, 360px)",
  overflow: "auto",
  flex: "none",
} as const

export type FollowupEdit = Pick<FollowupDraft & { id: string }, "id" | "prompt" | "context">
type FollowupItem = FollowupDraft & { id: string }
export type FollowupView = { id: string; text: string }

export type FollowupQueueApi = {
  queueEnabled: () => boolean
  queue: (draft: FollowupDraft) => void
  queued: () => FollowupView[]
  edit: () => FollowupEdit | undefined
  clearEdit: () => void
  sendNow: (id: string | undefined) => void
  editItem: (id: string) => void
}

export function SessionBoard() {
  const composer = createSessionComposerController()
  const followup = createFollowupQueue(composer)
  const language = useLanguage()
  return (
    <>
      <SessionHeader />
      <SessionFeed composer={composer} blocked={!!composer.permissionRequest() || !!composer.questionRequest()} />
      <div class="comp">
        <div id="dockstk" style={DOCK_STACK_STYLE}>
          <SessionDocks composer={composer} followup={followup} />
        </div>
        <SessionComposer followup={followup} />
        {/* Status strip per mock .st; hint copy exists in en.ts. The shell's
            debug-docks preview intentionally renders nothing here: fake dock
            data would break the anti-fake rule. */}
        <div class="st">
          <span>{language.t("ocv2.composer.hint")}</span>
        </div>
      </div>
    </>
  )
}

// Minimal follow-up queue mirroring pages/session.tsx's persisted store shape
// and sendFollowupDraft pipeline. Ownership capture, scroll restoration and the
// draft-edit composition survive through the shared prompt state in
// session-composer (followup.edit feeds PromptInputV2's edit prop).
function createFollowupQueue(composer: SessionComposerController): FollowupQueueApi {
  const { params } = useSessionLayout()
  const sdk = useSDK()
  const serverSDK = useServerSDK()
  const serverSync = useServerSync()
  const sync = useSync()
  const language = useLanguage()
  const settings = useSettings()
  const [store, setStore] = persisted(
    Persist.serverWorkspace(serverSDK().scope, sdk().directory, "followup", ["followup.v1"]),
    createStore<{
      items: Record<string, FollowupItem[] | undefined>
      failed: Record<string, string | undefined>
      paused: Record<string, boolean | undefined>
      edit: Record<string, FollowupEdit | undefined>
    }>({
      items: {},
      failed: {},
      paused: {},
      edit: {},
    }),
  )
  const busy = (sessionID: string) => sync().data.session_working(sessionID)
  const items = () => (params.id ? (store.items[params.id] ?? []) : [])
  const sending = (sessionID: string) => mutation.isPending && mutation.variables?.sessionID === sessionID
  const fail = (error: unknown) => {
    showToast({
      title: language.t("common.requestFailed"),
      description: error instanceof Error ? error.message : String(error),
    })
  }
  const mutation = useMutation(() => ({
    mutationFn: async (input: { sessionID: string; id: string }) => {
      const item = store.items[input.sessionID]?.find((entry) => entry.id === input.id)
      if (!item) return
      setStore("failed", input.sessionID, undefined)
      const ok = await sendFollowupDraft({
        api: sdk().api.session,
        sync: sync(),
        serverSync: serverSync(),
        draft: item,
        optimisticBusy: item.sessionDirectory === sdk().directory,
      }).catch((error: unknown) => {
        setStore("failed", input.sessionID, input.id)
        fail(error)
        return false
      })
      if (!ok) return
      setStore("items", input.sessionID, (list) => (list ?? []).filter((entry) => entry.id !== input.id))
    },
  }))
  const send = (sessionID: string, id: string) => {
    if (sync().session.get(sessionID)?.parentID) return
    if (sending(sessionID)) return
    void mutation.mutateAsync({ sessionID, id })
  }
  // Auto-send when the session turns idle, mirroring the legacy page behaviour.
  createEffect(() => {
    const sessionID = params.id
    if (!sessionID) return
    const item = (store.items[sessionID] ?? [])[0]
    if (!item) return
    if (store.failed[sessionID] === item.id) return
    if (store.paused[sessionID]) return
    if (composer.blocked()) return
    if (busy(sessionID)) return
    if (sync().session.get(sessionID)?.parentID) return
    send(sessionID, item.id)
  })
  const text = (draft: FollowupDraft) => {
    const line = draft.prompt
      .map((part) => {
        if (part.type === "image") return `[image:${part.filename}]`
        if (part.type === "file") return `[file:${part.path}]`
        if (part.type === "agent") return `@${part.name}`
        return part.content
      })
      .join("")
      .split(/\r?\n/)
      .map((entry) => entry.trim())
      .find((entry) => !!entry)
    return line ?? `[${language.t("common.attachment")}]`
  }
  return {
    queueEnabled: () =>
      !!params.id && settings.general.followup() === "queue" && busy(params.id) && !composer.blocked() &&
      !sessionIdling(sync().data.message[params.id] ?? [], sync().data.part) &&
      !sessionWaitingForTask(sync().data.message[params.id] ?? [], sync().data.part) &&
      !workingDescendant(Object.values(serverSync().session.data.info).flatMap(value => value ? [value] : []), params.id, id => sync().data.session_working(id)),
    queue: (draft) => {
      setStore("items", draft.sessionID, (list) => [...(list ?? []), { id: Identifier.ascending("message"), ...draft }])
      setStore("paused", draft.sessionID, undefined)
      setStore("failed", draft.sessionID, undefined)
    },
    queued: () => items().map((item) => ({ id: item.id, text: text(item) })),
    edit: () => (params.id ? store.edit[params.id] : undefined),
    clearEdit: () => {
      const id = params.id
      if (!id) return
      setStore("edit", id, undefined)
    },
    sendNow: (id) => {
      const sessionID = params.id
      if (!sessionID || !id || sending(sessionID)) return
      setStore("paused", sessionID, undefined)
      setStore("failed", sessionID, undefined)
      send(sessionID, id)
    },
    editItem: (id) => {
      const sessionID = params.id
      if (!sessionID || sending(sessionID)) return
      const item = items().find((entry) => entry.id === id)
      if (!item) return
      setStore("items", sessionID, (list) => (list ?? []).filter((entry) => entry.id !== id))
      setStore("failed", sessionID, (value) => (value === id ? undefined : value))
      setStore("edit", sessionID, { id: item.id, prompt: item.prompt, context: item.context })
    },
  }
}
