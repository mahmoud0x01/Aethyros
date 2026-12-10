// wave-2 owner: gates — moss i18n strings for the debug gate boards
// (splash / connection gate / server-start error). Merged by ./index.ts; keep
// the `strings` export and the satisfies constraint.
export const strings = {
  "moss.gates.splash.title": "Starting local server",
  "moss.gates.splash.checking": "checking {{server}}",
  "moss.gates.gate.title": "Could not reach {{server}}",
  "moss.gates.gate.retrying": "Retrying automatically…",
  "moss.gates.gate.poll": "Health re-checks every second",
  "moss.gates.start.title": "Something went wrong",
  "moss.gates.start.subtitle": "An error occurred while starting the local server.",
  "moss.gates.start.restart": "Restart",
  "moss.gates.start.exportLogs": "Export logs",
  "moss.gates.start.meta": "v{{version}}",
} as const satisfies Record<string, string>
