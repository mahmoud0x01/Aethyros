import type { Page, Route } from "@playwright/test"
import type { MockServerConfig } from "../../utils/mock-server"

// The performance server serves the production build, which targets its own
// origin, so all SDK fetches land on the app port while
// performance/playwright.config.ts forces PLAYWRIGHT_SERVER_PORT onto it.
// Unmatched requests fall through the shared mock's route.fallback() to the
// preview server, which answers with index.html and the client rejects HTML
// responses ("Request is not supported"). This route is registered before the
// shared mock so that fallback cascades here; it answers the two protocol-v1
// paths the app probes at boot and delegates everything else to the shared
// regression mock, unchanged.
export async function mockOpenCodeServer(page: Page, config: MockServerConfig) {
  await page.route("**/*", async (route: Route) => {
    const url = new URL(route.request().url())
    const appPort = new URL(
      process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${process.env.PLAYWRIGHT_PORT ?? "3000"}`,
    ).port
    if (url.port !== appPort) return route.fallback()
    if (url.pathname === "/api/health") return json(route, { healthy: true, version: "2.0.0", pid: 1 })
    // The v2 client resolves pty.shells() to a bare array (its generated 200
    // schema), unlike the legacy /api/pty/shells location envelope.
    if (url.pathname === "/pty/shells") return json(route, [])
    return route.fallback()
  })
  const shared = await import("../../utils/mock-server")
  return shared.mockOpenCodeServer(page, config)
}

function json(route: Route, body: unknown) {
  return route.fulfill({
    status: 200,
    contentType: "application/json",
    headers: {
      "access-control-allow-origin": "*",
      "access-control-expose-headers": "x-next-cursor",
    },
    body: JSON.stringify(body ?? null),
  })
}
