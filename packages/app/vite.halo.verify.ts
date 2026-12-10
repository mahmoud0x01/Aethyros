import { defineConfig, mergeConfig } from "vite"
import app from "./vite.config"

export default mergeConfig(app, defineConfig({
  define: { "import.meta.env.VITE_OPENCODE_HALO": JSON.stringify(process.env.HALO_VERIFY === "1") },
}))
