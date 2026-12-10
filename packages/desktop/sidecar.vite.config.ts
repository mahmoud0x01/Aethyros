// Aethyros: builds only the engine sidecar (out/main/sidecar.js + chunks), without Electron's renderer or the app UI.
// Used for the Linux build (packages/desktop-linux) and anywhere the full desktop build is not needed.
import { defineConfig } from "vite"
import { builtinModules } from "node:module"
import * as fs from "node:fs/promises"

const SERVER = "../opencode/dist/node"
const nodePtyPkg = `@lydell/node-pty-${process.platform}-${process.arch}`

export default defineConfig({
  define: { "import.meta.env.AETHYROS_ENGINE_CHANNEL": JSON.stringify(process.env.AETHYROS_ENGINE_CHANNEL ?? "fork") },
  build: {
    ssr: "src/main/sidecar.ts",
    outDir: "out/main",
    emptyOutDir: false,
    target: "node22",
    minify: false,
    sourcemap: false,
    rollupOptions: {
      external: [nodePtyPkg, ...builtinModules, ...builtinModules.map((m) => `node:${m}`)],
      output: {
        format: "es",
        entryFileNames: "sidecar.js",
        chunkFileNames: "chunks/[name]-[hash].js",
        banner: `
// -- CommonJS Shims --
import __cjs_mod__ from 'node:module';
const __filename = import.meta.filename;
const __dirname = import.meta.dirname;
const require = __cjs_mod__.createRequire(import.meta.url);
`,
      },
    },
  },
  ssr: { noExternal: true, external: [nodePtyPkg] },
  plugins: [
    {
      name: "aethyros:node-pty-narrower",
      enforce: "pre",
      resolveId(s) {
        if (s === "@lydell/node-pty") return { id: nodePtyPkg, external: true }
      },
    },
    {
      name: "aethyros:virtual-server-module",
      enforce: "pre",
      resolveId(id) {
        if (id === "virtual:opencode-server") return this.resolve(`${SERVER}/node.js`)
      },
    },
    {
      name: "aethyros:copy-server-assets",
      async writeBundle() {
        await fs.mkdir("./out/main/chunks", { recursive: true })
        for (const l of await fs.readdir(SERVER)) {
          if (l.endsWith(".wasm")) await fs.writeFile(`./out/main/chunks/${l}`, await fs.readFile(`${SERVER}/${l}`))
        }
      },
    },
  ],
})
