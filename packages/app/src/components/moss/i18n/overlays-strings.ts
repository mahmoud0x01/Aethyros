// wave-2 owner: overlays — moss i18n strings for the command palette, the
// settings sheet and the status popover. Existing shared keys (palette.*,
// settings.*, status.popover.*, dialog.*) stay in en.ts and en-shared sources;
// only new moss.* copy lives here. Merged by ./index.ts; keep the `strings`
// export and the satisfies constraint.
export const strings = {
  "moss.overlays.palette.title": "Command palette",
  "moss.overlays.palette.footerNav": "↑ ↓ open",
  "moss.overlays.palette.footerEsc": "Esc close",
  "moss.overlays.settings.title": "Settings",
  "moss.overlays.settings.version": "v{{version}}",
  "moss.overlays.settings.permissions.title": "Auto-accept permissions",
  "moss.overlays.settings.permissions.description": "Skip the permission dock for known patterns",
  "moss.overlays.settings.mossDesign.title": "Use flat moss design",
  "moss.overlays.settings.mossDesign.description": "Moss flat tone-on-tone interface. Reloads the app when changed.",
  "moss.overlays.settings.mossDesign.badge": "v2",
  "moss.overlays.status.healthy": "healthy",
  "moss.overlays.status.unreachable": "unreachable",
  "moss.overlays.status.lspConnected": "connected",
  "moss.overlays.status.lspError": "error",
  "moss.overlays.status.authRow": "needs auth · click to authenticate",
  "moss.overlays.status.failedDetail": "failed · {{reason}}",
  "moss.overlays.status.mcpNote": "MCPs configured in opencode.json",
  "moss.overlays.status.noDirectory": "Open a project to see MCP and LSP status.",
  "moss.overlays.status.close": "Close",
  "moss.overlays.status.toggleTitle": "Toggle {{name}}",
} as const satisfies Record<string, string>
