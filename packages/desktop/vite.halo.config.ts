import { fileURLToPath } from "node:url"
import { defineConfig } from "vite"
import appPlugin from "../app/vite.js"

const fromHere = (path: string) => fileURLToPath(new URL(path, import.meta.url))

// The macOS package reuses the installed v2 Electron main process and sidecar.
export default defineConfig({
  root: fromHere("./src/renderer"),
  publicDir: fromHere("../app/public"),
  base: "./",
  plugins: [
    {
      name: "opencode:halo-title",
      transformIndexHtml: {
        order: "pre",
        handler: (html) => html.replace("<title>OpenCode</title>", "<title>Opencode Fork v3 · Halo</title>")
          .replace('src="./oc-theme-preload.js"', 'src="/oc-theme-preload.js"')
          .replace('href="./favicon-v3.svg"', 'href="./assets/halo/icon.svg"'),
      },
    },
    appPlugin,
  ],
  define: { "import.meta.env.VITE_OPENCODE_HALO": "true" },
  build: {
    outDir: fromHere("./out/halo-renderer"),
    emptyOutDir: true,
  },
})
