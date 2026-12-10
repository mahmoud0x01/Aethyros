import { sentryVitePlugin } from "@sentry/vite-plugin"
import { defineConfig } from "electron-vite"
import appPlugin from "@opencode-ai/app/vite"
import * as fs from "node:fs/promises"

const AETHYROS_ENGINE_SERVER_DIST = "../opencode/dist/node"
const lowMemory = process.env.AETHYROS_ENGINE_LOW_MEMORY_BUILD === "1"

const channel = (() => {
  const raw = process.env.AETHYROS_ENGINE_CHANNEL
  if (raw === "dev" || raw === "beta" || raw === "prod" || raw === "fork" || raw === "v2") return raw
  if (process.env.AETHYROS_ENGINE_CHANNEL === "latest") return "prod"
  return "dev"
})()

const nodePtyPkg = `@lydell/node-pty-${process.platform}-${process.arch}`

const sentry =
  process.env.SENTRY_AUTH_TOKEN && process.env.SENTRY_ORG && process.env.SENTRY_PROJECT
    ? sentryVitePlugin({
        authToken: process.env.SENTRY_AUTH_TOKEN,
        org: process.env.SENTRY_ORG,
        project: process.env.SENTRY_PROJECT,
        telemetry: false,
        release: {
          name: process.env.SENTRY_RELEASE ?? process.env.VITE_SENTRY_RELEASE,
        },
        sourcemaps: {
          assets: "./out/renderer/**",
          filesToDeleteAfterUpload: "./out/renderer/**/*.map",
        },
      })
    : false

export default defineConfig({
  main: {
    define: {
      "import.meta.env.AETHYROS_ENGINE_CHANNEL": JSON.stringify(channel),
    },
    build: {
      rollupOptions: {
        input: { index: "src/main/index.ts", sidecar: "src/main/sidecar.ts" },
        // Bun already bundled this server. Avoid parsing it again on memory-constrained desktops.
        ...(lowMemory ? { external: ["virtual:opencode-server"] } : {}),
        // Keep this identical to electron-vite's Node 20.11+ shim. Its regex insertion can
        // corrupt bundled TypeScript, while a Rollup banner places the shim safely.
        output: {
          ...(lowMemory ? { paths: { "virtual:opencode-server": "./chunks/opencode-server.js" } } : {}),
          banner: `
// -- CommonJS Shims --
import __cjs_mod__ from 'node:module';
const __filename = import.meta.filename;
const __dirname = import.meta.dirname;
const require = __cjs_mod__.createRequire(import.meta.url);
`,
        },
      },
      externalizeDeps: { include: [nodePtyPkg] },
    },
    plugins: [
      {
        name: "opencode:node-pty-narrower",
        enforce: "pre",
        resolveId(s) {
          if (s === "@lydell/node-pty") return nodePtyPkg
        },
      },
      {
        name: "opencode:virtual-server-module",
        enforce: "pre",
        resolveId(id) {
          if (!lowMemory && id === "virtual:opencode-server") return this.resolve(`${AETHYROS_ENGINE_SERVER_DIST}/node.js`)
        },
      },
      {
        name: "opencode:copy-server-assets",
        async writeBundle() {
          await fs.mkdir("./out/main/chunks", { recursive: true })
          for (const l of await fs.readdir(AETHYROS_ENGINE_SERVER_DIST)) {
            if (lowMemory && l === "node.js") {
              const server = await fs.readFile(`${AETHYROS_ENGINE_SERVER_DIST}/${l}`, "utf-8")
              await fs.writeFile("./out/main/chunks/opencode-server.js", server.replaceAll('"@lydell/node-pty"', JSON.stringify(nodePtyPkg)))
              continue
            }
            if (!l.endsWith(".wasm")) continue
            await fs.writeFile(`./out/main/chunks/${l}`, await fs.readFile(`${AETHYROS_ENGINE_SERVER_DIST}/${l}`))
          }
        },
      },
    ],
  },
  preload: {
    build: {
      rollupOptions: {
        input: { index: "src/preload/index.ts" },
        output: {
          format: "cjs",
          entryFileNames: "[name].js",
        },
      },
    },
  },
  renderer: {
    plugins: [appPlugin, sentry],
    publicDir: "../../../app/public",
    root: "src/renderer",
    build: {
      sourcemap: !lowMemory,
      rollupOptions: {
        input: {
          main: "src/renderer/index.html",
        },
      },
    },
  },
})
