// wave-2 owner: home-board — moss i18n strings (keys prefixed moss.home…).
// Merged by ./index.ts; keep the `strings` export and the satisfies constraint.
// The headline splits on the mock's <br> so each line is a complete phrase.
// command.session.new (en.ts) is reused for the New session button.
export const strings = {
  "moss.home.headline1": "Pick up",
  "moss.home.headline2": "where you left.",
  "moss.home.projects": "Projects",
  "moss.home.sessions": "Sessions",
  "moss.home.today": "Today",
  "moss.home.yesterday": "Yesterday",
  "moss.home.older": "Older",
  "moss.home.addProject": "Add project",
  "moss.home.recentlyClosed": "Recently closed",
  "moss.home.reAdd": "Re-add",
  "moss.home.empty": "No projects yet",
} as const satisfies Record<string, string>
