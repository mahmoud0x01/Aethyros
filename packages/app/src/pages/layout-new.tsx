import { createEffect, Show, Suspense, type ParentProps } from "solid-js"
import { createStore } from "solid-js/store"
import { Ocv2Rail } from "@/components/ocv2/rail"
import { useLayout } from "@/context/layout"
import { Persist, persisted } from "@/utils/persist"
import { useSettings } from "@/context/settings"
import { DebugBar } from "@/components/debug-bar"
import { TabsInfoPopup } from "@/components/help-button"
import { Titlebar, type TitlebarUpdate } from "@/components/titlebar"
import { usePlatform } from "@/context/platform"
import { setV2Toast, ToastRegion } from "@/utils/toast"

export default function NewLayout(props: ParentProps) {
  const platform = usePlatform()
  const settings = useSettings()
  const layout = useLayout()
  const [ocv2State, setOcv2State, , ocv2Ready] = persisted(
    Persist.global("ocv2.shell"),
    createStore({ initialized: false }),
  )
  createEffect(() => {
    if (!settings.general.v2Design() || !ocv2Ready() || ocv2State.initialized) return
    layout.sidebar.open()
    layout.projects.list().forEach((project) => layout.projects.expand(project.worktree))
    setOcv2State("initialized", true)
  })
  const [state, setState] = createStore({ debugTools: true })

  createEffect(() => setV2Toast(true))

  const update: TitlebarUpdate = {
    version: () => {
      const state = platform.updater?.state()
      if (state?.status !== "ready") return
      return state.version
    },
    installing: () => platform.updater?.state().status === "installing",
    install: () => void platform.updater?.install(),
  }

  return (
    <div
      class="relative bg-v2-background-bg-deep flex-1 min-h-0 min-w-0 flex flex-col select-none [&_input]:select-text [&_textarea]:select-text [&_[contenteditable]]:select-text"
      classList={{ "ocv2-shell": settings.general.v2Design() }}
      style={{
        "padding-top": settings.general.v2Design()
          ? "calc(12px + env(safe-area-inset-top, 0px))"
          : "env(safe-area-inset-top, 0px)",
        "padding-bottom": settings.general.v2Design()
          ? "calc(12px + env(safe-area-inset-bottom, 0px))"
          : "env(safe-area-inset-bottom, 0px)",
      }}
    >
      <Titlebar
        update={update}
        debugTools={
          import.meta.env.DEV
            ? { visible: state.debugTools, toggle: () => setState("debugTools", (value) => !value) }
            : undefined
        }
      />
      <div class="flex-1 min-h-0 min-w-0 flex" classList={{ "ocv2-workspace": settings.general.v2Design() }}>
        <Show when={settings.general.v2Design()}>
          <Ocv2Rail />
        </Show>
        <main class="flex-1 min-h-0 min-w-0 overflow-x-hidden flex flex-col items-start contain-strict">
          <Suspense>{props.children}</Suspense>
        </main>
      </div>
      {import.meta.env.DEV && state.debugTools && <DebugBar inline />}
      <TabsInfoPopup />
      <ToastRegion v2 />
    </div>
  )
}
