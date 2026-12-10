// wave-2 owner: gates — sparking debug gate boards driven by shell.debugBoard():
// "splash" (starting local server), "gate" (server unreachable) and "start"
// (server-start error). All copy is real server/platform state; the REAL
// upstream ConnectionGate in app.tsx stays legacy-styled and untouched.
// Anti-fake omissions (no renderer data source in platform context): the mock's
// 38%-width pulse progress strip on splash (no boot progress event exists), the
// `.errbox` sidecar stack trace + "Server log:" path on start (platform exposes
// no sidecar boot stream to the renderer), the mock's brand/channel meta token
// ("Fork Desktop · v2 channel") and the Discord + "Report error" actions (no
// wired action). Splash copy makes no retry-cadence claim — the blocking
// startup health check loops without a per-second timer upstream.
import { For, Match, Show, Switch, createMemo } from "solid-js"

import { useLanguage } from "@/context/language"
import { usePlatform } from "@/context/platform"
import { ServerConnection, serverName, useServer } from "@/context/server"
import { useUpdaterAction } from "@/components/updater-action"

import { useShellState } from "../shell-state"

export function GatesBoard() {
  return (
    <Switch>
      <Match when={useShellState().debugBoard() === "splash"}>
        <SplashBoard />
      </Match>
      <Match when={useShellState().debugBoard() === "gate"}>
        <GateBoard />
      </Match>
      <Match when={useShellState().debugBoard() === "start"}>
        <StartBoard />
      </Match>
    </Switch>
  )
}

function SplashBoard() {
  const language = useLanguage()
  const server = useServer()
  return (
    <section class="view ctr on" data-name="moss-splash" aria-busy="true">
      <div>
        <div class="ring" style={{ width: "74px", height: "74px", margin: "0 auto 26px" }} />
        <h1 class="big" style={{ "font-size": "clamp(34px,4.6vw,64px)" }}>
          {language.t("moss.gates.splash.title")}
        </h1>
        <p class="mut" style={{ "margin-top": "14px", font: "15px var(--m)" }}>
          {language.t("moss.gates.splash.checking", { server: server.name || server.key })}
        </p>
      </div>
    </section>
  )
}

// The real gate re-checks server health every second (app.tsx ConnectionError
// interval), so the poll note repeats upstream behavior truthfully. Switching
// servers here takes the app out of the debug board like the mock's data-back.
function GateBoard() {
  const shell = useShellState()
  const language = useLanguage()
  const server = useServer()
  const others = createMemo(() => server.list.filter((connection) => ServerConnection.key(connection) !== server.key))
  return (
    <div class="gate on" data-name="moss-gate" role="alertdialog">
      <h1 class="big">{language.t("moss.gates.gate.title", { server: server.name || server.key })}</h1>
      <p style={{ "font-size": "20px", "font-weight": 700 }}>{language.t("moss.gates.gate.retrying")}</p>
      <div class="lst">
        <For each={others()}>
          {(connection) => {
            const key = ServerConnection.key(connection)
            return (
              <button
                type="button"
                onClick={() => {
                  server.setActive(key)
                  shell.setDebugBoard(null)
                }}
              >
                {serverName(connection)}
              </button>
            )
          }}
        </For>
        <span class="mut" style={{ "font-size": "14px", "align-self": "center" }}>
          {language.t("moss.gates.gate.poll")}
        </span>
      </div>
    </div>
  )
}

function StartBoard() {
  const language = useLanguage()
  const platform = usePlatform()
  const updater = useUpdaterAction()
  return (
    <section class="view ctr on" data-name="moss-start">
      <div style={{ "max-width": "760px" }}>
        <h1 class="big" style={{ "font-size": "clamp(34px,4.6vw,64px)" }}>
          {language.t("moss.gates.start.title")}
        </h1>
        <p class="mut" style={{ "margin-top": "12px", "font-size": "17px" }}>
          {language.t("moss.gates.start.subtitle")}
        </p>
        <div class="acts" style={{ "margin-top": "24px", "justify-content": "center" }}>
          <button type="button" class="btn" onClick={() => void platform.restart()}>
            {language.t("moss.gates.start.restart")}
          </button>
          <Show when={typeof platform.exportDebugLogs === "function"}>
            <button type="button" class="btn q" onClick={() => void platform.exportDebugLogs?.()}>
              {language.t("moss.gates.start.exportLogs")}
            </button>
          </Show>
          <Show when={platform.updater}>
            <button type="button" class="btn q" onClick={() => void updater.run()}>
              {language.t(updater.action().label)}
            </button>
          </Show>
        </div>
        <p class="mut" style={{ "margin-top": "20px", "font-size": "14px" }}>
          {language.t("moss.gates.start.meta", { version: platform.version ?? "" })}
        </p>
      </div>
    </section>
  )
}
