import { createEffect, onCleanup, onMount, Show, type JSX } from "solid-js"
import { createStore } from "solid-js/store"
import { useLanguage } from "@/context/language"
import { MossIcon } from "./icon"

// Keep growth inside the card. Scrolling history is a reader-owned action;
// incoming deltas must never steal it, even when the outer chat follows live.
export function LiveBuffer(props: { active: boolean; label: string; children: JSX.Element }) {
  const language = useLanguage()
  const [view, setView] = createStore({ following: true, above: false, below: false })
  let viewport!: HTMLDivElement
  let content!: HTMLDivElement
  let frame: number | undefined
  let previous = 0
  let reduced = false
  const cancel = () => {
    if (frame !== undefined) cancelAnimationFrame(frame)
    frame = undefined
    previous = 0
  }
  const measure = () => {
    const gap = viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop
    setView({ above: viewport.scrollTop > 2, below: gap > 8 })
    return gap
  }
  const follow = () => {
    if (!viewport || !props.active || !view.following || document.hidden || frame !== undefined) return
    const tick = (now: number) => {
      frame = undefined
      if (!props.active || !view.following || document.hidden) return
      const gap = viewport.scrollHeight - viewport.clientHeight - viewport.scrollTop
      const delta = previous ? Math.min(64, now - previous) : 16
      previous = now
      // Chromium may round subpixel scroll increments to zero. Snap the last
      // few pixels so a fractional remainder cannot keep a RAF alive forever.
      if (reduced || gap < 4) viewport.scrollTop = viewport.scrollHeight
      else viewport.scrollTop += gap * (1 - Math.exp(-delta / 65))
      if (measure() > 1) frame = requestAnimationFrame(tick)
      else previous = 0
    }
    frame = requestAnimationFrame(tick)
  }
  const pause = () => { setView("following", false); cancel() }
  createEffect(() => {
    if (props.active) follow()
    else cancel()
  })
  onMount(() => {
    const motion = matchMedia("(prefers-reduced-motion: reduce)")
    const preference = () => { reduced = motion.matches; follow() }
    const visibility = () => { if (document.hidden) cancel(); else follow() }
    preference()
    const observer = new ResizeObserver(() => { measure(); follow() })
    const card = viewport.closest("details")
    const feed = viewport.closest(".tl")
    const fit = new ResizeObserver(() => {
      if (!card || !feed || !viewport.clientHeight) return
      const chrome = card.getBoundingClientRect().height - viewport.getBoundingClientRect().height
      viewport.style.setProperty("--moss-buffer-room", `${Math.max(48, feed.clientHeight - chrome - 64)}px`)
    })
    observer.observe(content)
    observer.observe(viewport)
    if (card) fit.observe(card)
    if (feed) fit.observe(feed)
    motion.addEventListener("change", preference)
    document.addEventListener("visibilitychange", visibility)
    onCleanup(() => {
      cancel()
      observer.disconnect()
      fit.disconnect()
      motion.removeEventListener("change", preference)
      document.removeEventListener("visibilitychange", visibility)
    })
  })
  return (
    <div class="moss-live-buffer" classList={{ "has-earlier": view.above, "has-later": view.below }}>
      <div ref={viewport} class="moss-live-buffer-viewport" role="region" aria-label={props.label} tabIndex={0}
        onWheel={event => { event.stopPropagation(); if (event.deltaY < 0) pause() }}
        onTouchStart={event => {event.stopPropagation(); pause()}}
        onTouchMove={event => event.stopPropagation()}
        onPointerDown={event => {event.stopPropagation(); pause()}}
        onKeyDown={event => {
          if (["ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", " "].includes(event.key)) event.stopPropagation()
          if (["ArrowUp", "PageUp", "Home"].includes(event.key)) pause()
        }}
        onScroll={() => {
          if (measure() <= 8 && !view.following) { setView("following", true); follow() }
        }}>
        <div ref={content} class="moss-live-buffer-content">{props.children}</div>
      </div>
      <Show when={props.active && !view.following && view.below}>
        <button type="button" class="moss-buffer-follow" aria-label={language.t("moss.activity.followOutput")}
          onClick={() => { setView("following", true); follow() }}>
          <MossIcon name="chev" />{language.t("moss.activity.followOutput")}
        </button>
      </Show>
    </div>
  )
}
