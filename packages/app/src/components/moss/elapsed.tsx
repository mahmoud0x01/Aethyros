import { createEffect, onCleanup } from "solid-js"
import { createStore } from "solid-js/store"

export function formatElapsed(start: number, end: number) {
  const seconds = Math.max(0, Math.floor((end - start) / 1000))
  const minutes = Math.floor(seconds / 60)
  return `${minutes >= 60 ? `${Math.floor(minutes / 60)}:` : ""}${String(minutes % 60).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`
}

// Wall-clock timestamps survive hidden-window timer throttling and remounts.
export function ElapsedTime(props: { start: number; end?: number; live: boolean; label: string }) {
  const [clock, setClock] = createStore({ now: Date.now() })
  createEffect(() => {
    if (!props.live) return
    const update = () => setClock("now", Date.now())
    update()
    const timer = window.setInterval(update, 1000)
    window.addEventListener("focus", update)
    document.addEventListener("visibilitychange", update)
    onCleanup(() => {
      clearInterval(timer)
      window.removeEventListener("focus", update)
      document.removeEventListener("visibilitychange", update)
    })
  })
  const end = () => props.live ? clock.now : props.end
  return <time class="moss-elapsed" aria-label={props.label} data-running={props.live} dateTime={end() === undefined ? undefined : `PT${Math.max(0, Math.floor((end()! - props.start) / 1000))}S`}>{end() === undefined ? "—" : formatElapsed(props.start, end()!)}</time>
}
