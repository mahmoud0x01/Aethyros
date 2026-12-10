declare global {
  const AETHYROS_ENGINE_VERSION: string
  const AETHYROS_ENGINE_CHANNEL: string
}

export const InstallationVersion = typeof AETHYROS_ENGINE_VERSION === "string" ? AETHYROS_ENGINE_VERSION : "local"
export const InstallationChannel = typeof AETHYROS_ENGINE_CHANNEL === "string" ? AETHYROS_ENGINE_CHANNEL : "local"
export const InstallationLocal = InstallationChannel === "local"
