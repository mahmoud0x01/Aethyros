#!/usr/bin/env bun

import { Script } from "@opencode-ai/script"
import path from "path"
import { fileURLToPath } from "url"

const __filename = fileURLToPath(import.meta.url)
const __dirname = path.dirname(__filename)
const dir = path.resolve(__dirname, "..")

process.chdir(dir)

const generated = await import("./generate.ts")

const lowMemory = process.env.AETHYROS_ENGINE_LOW_MEMORY_BUILD === "1"
const nodePtyPkg = `@lydell/node-pty-${process.platform}-${process.arch}`

const result = await Bun.build({
  target: "node",
  entrypoints: ["./src/node.ts"],
  outdir: "./dist/node",
  format: "esm",
  sourcemap: lowMemory ? "none" : "linked",
  external: lowMemory ? [nodePtyPkg] : ["jsonc-parser", "@lydell/node-pty"],
  plugins: lowMemory
    ? [
        {
          name: "standalone-desktop-server",
          setup(build) {
            build.onResolve({ filter: /^@lydell\/node-pty$/ }, () => ({ path: nodePtyPkg, external: true }))
            // The UMD entry uses indirect require calls that Bun cannot bundle.
            build.onResolve({ filter: /^jsonc-parser$/ }, () => ({
              path: Bun.resolveSync("jsonc-parser", dir).replace("/umd/", "/esm/"),
            }))
          },
        },
      ]
    : [],
  define: {
    AETHYROS_ENGINE_MODELS_DEV: generated.modelsData,
    AETHYROS_ENGINE_VERSION: `'${Script.version}'`,
    AETHYROS_ENGINE_CHANNEL: `'${Script.channel}'`,
  },
  files: {
    "opencode-web-ui.gen.ts": "",
  },
})

if (!result.success) {
  for (const log of result.logs) console.error(log)
  process.exit(1)
}
console.log("Build complete")
