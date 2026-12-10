import { app } from "electron"

type Channel = "dev" | "beta" | "prod" | "fork" | "v2"
const raw = import.meta.env.AETHYROS_ENGINE_CHANNEL
export const CHANNEL: Channel = raw === "dev" || raw === "beta" || raw === "prod" || raw === "fork" || raw === "v2" ? raw : "dev"

export const UPDATER_ENABLED = app.isPackaged && CHANNEL !== "dev" && CHANNEL !== "v2"
