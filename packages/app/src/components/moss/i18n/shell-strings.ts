// wave-2 owner: shell — moss i18n strings for the shell composition (this file).
// Reused copy that already exists in en.ts is referenced directly by key at
// call sites (home.title, command.session.new, titlebar.update,
// toast.update.action.installRestart, titlebar.updateVersion, theme.scheme.*),
// so only shell-exclusive labels live here.
export const strings = {
  "moss.shell.closeTab": "Close tab: {{title}}",
  "moss.shell.expandLeft": "Expand projects and sessions",
  "moss.shell.collapseLeft": "Collapse projects and sessions",
  "moss.shell.expandRight": "Expand inspector",
  "moss.shell.collapseRight": "Collapse inspector",
  "moss.shell.status": "Status",
  "moss.shell.theme": "Theme",
  "moss.shell.sessions": "Sessions",

  // Dev-QA board switcher (rendered only with import.meta.env.DEV).
  "moss.debug.navpill": "Board switcher",
  "moss.debug.label": "moss debug",
  "moss.debug.pill.splash": "splash",
  "moss.debug.pill.gate": "gate",
  "moss.debug.pill.start": "start",
  "moss.debug.pill.session": "session",
  "moss.debug.pill.docks": "docks",
  "moss.debug.pill.context": "context",
  "moss.debug.pill.review": "review",
  "moss.debug.pill.home": "home",
  "moss.debug.pill.draft": "draft",
  "moss.debug.pill.palette": "palette",
  "moss.debug.pill.settings": "settings",
  "moss.debug.pill.status": "status",
} as const satisfies Record<string, string>
