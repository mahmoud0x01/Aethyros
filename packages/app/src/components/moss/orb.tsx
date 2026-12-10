import { createEffect, onCleanup, onMount } from "solid-js"
import { MODE_FRAMES, paintFrame, resolvePreset, type OrbSize, type OrbState } from "./vendor/thinking-orbs/engine"

export type { OrbState }

type Entry = { canvas: HTMLCanvasElement; state: () => OrbState; size: () => OrbSize; visible: boolean }
const entries = new Set<Entry>()
let frame: number | undefined
let elapsed = 0
let previous = 0
let dark = true
let motionReduced = false
let dispose: (() => void) | undefined
const reduced = () => motionReduced

function paint(entry: Entry) {
  const size = entry.size()
  const ratio = Math.min(window.devicePixelRatio || 1, 2)
  if (entry.canvas.width !== size * ratio) entry.canvas.width = size * ratio
  if (entry.canvas.height !== size * ratio) entry.canvas.height = size * ratio
  const ctx = entry.canvas.getContext("2d")
  if (!ctx) return
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0)
  ctx.clearRect(0, 0, size, size)
  const preset = resolvePreset(entry.state(), size)
  paintFrame(ctx, MODE_FRAMES[preset.mode](size, (reduced() ? 0.6 : elapsed) * preset.speed, preset.opts), dark)
}

function schedule() {
  if (frame !== undefined || document.hidden || ![...entries].some((entry) => entry.visible)) return
  if (reduced()) {
    entries.forEach((entry) => {
      if (entry.visible) paint(entry)
    })
    return
  }
  frame = requestAnimationFrame((now) => {
    frame = undefined
    elapsed += previous ? Math.min((now - previous) / 1000, 0.05) : 0
    previous = now
    entries.forEach((entry) => {
      if (entry.visible) paint(entry)
    })
    schedule()
  })
}

function register(entry: Entry) {
  entries.add(entry)
  if (!dispose) {
    const appearance = () => {
      dark = getComputedStyle(document.body).getPropertyValue("--g0").trim() === "#121410"
      motionReduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches
    }
    appearance()
    const observer = new MutationObserver(() => {
      appearance()
      entries.forEach(paint)
      schedule()
    })
    observer.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-color-scheme", "data-theme", "class"],
    })
    observer.observe(document.body, { attributes: true, attributeFilter: ["data-color-scheme", "class"] })
    const media = window.matchMedia("(prefers-reduced-motion: reduce)")
    const update = () => {
      appearance()
      if (frame !== undefined) cancelAnimationFrame(frame)
      frame = undefined
      previous = 0
      if (!document.hidden) entries.forEach(paint)
      schedule()
    }
    document.addEventListener("visibilitychange", update)
    media.addEventListener("change", update)
    window.addEventListener("resize", update)
    dispose = () => {
      observer.disconnect()
      document.removeEventListener("visibilitychange", update)
      media.removeEventListener("change", update)
      window.removeEventListener("resize", update)
    }
  }
  const observer = new IntersectionObserver(([value]) => {
    entry.visible = value.isIntersecting
    if (entry.visible) paint(entry)
    schedule()
  })
  observer.observe(entry.canvas)
  paint(entry)
  schedule()
  return () => {
    observer.disconnect()
    entries.delete(entry)
    if (entries.size) return
    if (frame !== undefined) cancelAnimationFrame(frame)
    frame = undefined
    previous = 0
    dispose?.()
    dispose = undefined
  }
}

export function ActionOrb(props: { state: OrbState; size?: OrbSize; label: string }) {
  let canvas!: HTMLCanvasElement
  onMount(() => onCleanup(register({ canvas, state: () => props.state, size: () => props.size ?? 20, visible: true })))
  createEffect(() => {
    props.state
    props.size
    if (canvas) paint({ canvas, state: () => props.state, size: () => props.size ?? 20, visible: true })
  })
  return (
    <canvas
      ref={canvas}
      class="action-orb"
      data-orb={props.state}
      data-orb-size={props.size ?? 20}
      width={props.size ?? 20}
      height={props.size ?? 20}
      style={{ width: `${props.size ?? 20}px`, height: `${props.size ?? 20}px` }}
      role="img"
      aria-label={props.label}
    />
  )
}
