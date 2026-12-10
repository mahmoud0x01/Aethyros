// wave-2 owner: rail-board — moss i18n strings (keys prefixed moss.rail…). Merged
// by ./index.ts; keep the `strings` export and the satisfies constraint.
// Reused copy that already exists in en.ts is referenced directly by key at
// call sites (ocv2.rail.search, command.session.new, sidebar.settings,
// sidebar.help), so only rail-exclusive labels live here. The opencode/fork
// brand wordmark stays literal markup (product name, no key).
export const strings = {
  "moss.rail.section": "Projects and sessions",
  "moss.rail.viewAll": "View all sessions",
  "moss.rail.viewLess": "Show latest",
  "moss.rail.dot.run": "Running",
  "moss.rail.dot.wait": "Waiting for agents or tools",
  "moss.rail.dot.need": "Needs you",
  "moss.rail.dot.done": "Done",
  "moss.rail.dot.idle": "Idle",
  "moss.rail.noSessions": "No sessions yet",
} as const satisfies Record<string, string>
