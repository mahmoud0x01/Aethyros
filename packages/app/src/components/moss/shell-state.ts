// Shell-level UI state for the moss design, shared by the shell topbar and the
// wave-2 boards (overlays/gates render pop/palette/settings; session/panels
// read side-panel and debug overrides). Keep everything local: this is layout
// state, not data fetching.
import { makeEventListener } from "@solid-primitives/event-listener"
import { createStore } from "solid-js/store"
import { createSimpleContext } from "@opencode-ai/ui/context"

// Dev-QA boards that fall outside real routes; the gates board renders the
// matching full-board state when one is set.
export type MossDebugBoard = "splash" | "gate" | "start"

// Side inspector state; `review` is the mock's default tab.
export type MossSidePanel = "review" | "files" | "context"

type MossShellStore = {
  leftCollapsed: boolean
  rightCollapsed: boolean
  paletteOpen: boolean
  settingsOpen: boolean
  statusOpen: boolean
  sidePanel: MossSidePanel
  sidePanelRevision: number
  debugBoard: MossDebugBoard | null
  debugDocks: boolean
}

export const { use: useShellState, provider: MossShellStateProvider } = createSimpleContext({
  name: "MossShellState",
  gate: false,
  init: () => {
    const [state, setState] = createStore<MossShellStore>({
      leftCollapsed: window.matchMedia("(max-width: 767px)").matches,
      rightCollapsed: window.matchMedia("(max-width: 1199px)").matches,
      paletteOpen: false,
      settingsOpen: false,
      statusOpen: false,
      sidePanel: "review",
      sidePanelRevision: 0,
      debugBoard: null,
      debugDocks: false,
    })

    const narrow = window.matchMedia("(max-width: 767px)")
    const compact = window.matchMedia("(max-width: 1199px)")
    makeEventListener(narrow, "change", event => { if (event.matches) setState({leftCollapsed:true,rightCollapsed:true}) })
    makeEventListener(compact, "change", event => { if (event.matches) setState("rightCollapsed",true) })

    const closeAll = () =>
      setState({
        statusOpen: false,
        paletteOpen: false,
        settingsOpen: false,
        debugBoard: null,
      })

    // Escape closes shell-level surfaces, mirroring the mock's global handler.
    // Boards may also handle dim-click dismissal; this only ever closes.
    makeEventListener(window, "keydown", (event) => {
      if (event.key !== "Escape") return
      if (!state.statusOpen && !state.paletteOpen && !state.settingsOpen && !state.debugBoard) return
      closeAll()
    })


    return {
      leftCollapsed: () => state.leftCollapsed,
      rightCollapsed: () => state.rightCollapsed,
      toggleLeft: () => {
        if (narrow.matches && state.leftCollapsed) setState("rightCollapsed",true)
        setState("leftCollapsed", value => !value)
      },
      toggleRight: () => {
        if (narrow.matches && state.rightCollapsed) setState("leftCollapsed",true)
        setState("rightCollapsed", value => !value)
      },
      paletteOpen: () => state.paletteOpen,
      setPaletteOpen(next = true) {
        setState("paletteOpen", next)
      },
      togglePalette() {
        setState("paletteOpen", !state.paletteOpen)
        setState("settingsOpen", false)
      },
      settingsOpen: () => state.settingsOpen,
      setSettingsOpen(next = true) {
        setState("settingsOpen", next)
      },
      toggleSettings() {
        setState("settingsOpen", !state.settingsOpen)
        setState("paletteOpen", false)
      },
      statusOpen: () => state.statusOpen,
      setStatusOpen(next = true) {
        setState("statusOpen", next)
      },
      toggleStatus() {
        setState("statusOpen", !state.statusOpen)
      },
      sidePanel: () => state.sidePanel,
      sidePanelRevision: () => state.sidePanelRevision,
      setSidePanel(next: MossSidePanel) {
        setState({ sidePanel: next, sidePanelRevision: state.sidePanelRevision + 1 })
      },
      debugBoard: () => state.debugBoard,
      setDebugBoard(next: MossDebugBoard | null) {
        setState("debugBoard", next)
      },
      debugDocks: () => state.debugDocks,
      setDebugDocks(next = true) {
        setState("debugDocks", next)
      },
      toggleDebugDocks() {
        setState("debugDocks", !state.debugDocks)
      },
      closeAll,
    }
  },
})

export type MossShellStateApi = ReturnType<typeof useShellState>
