// Applies the scoped .moss design root to <body> so portalled overlays inherit it too.
import { createEffect, onCleanup } from "solid-js"
import { useSettings } from "@/context/settings"

export function MossScope() {
  const settings = useSettings()
  createEffect(() => {
    if (typeof document === "undefined") return
    document.body.classList.toggle("moss", settings.general.mossDesign() === true)
    document.body.classList.toggle("halo", import.meta.env.VITE_OPENCODE_HALO === true)
  })
  onCleanup(() => {
    if (typeof document === "undefined") return
    document.body.classList.remove("moss", "halo")
  })
  return null
}
