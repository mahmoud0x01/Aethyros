import { createEffect, onCleanup, type Accessor } from "solid-js"

const lights = [
  [.2, .3, "124,245,200", .5],
  [.78, .22, "255,138,212", .42],
  [.5, .85, "96,140,255", .55],
  [.92, .8, "255,190,110", .32],
  [.05, .9, "120,90,255", .4],
] as const

// The prototype's React Bits-inspired Aurora, rendered on one low-resolution canvas.
export function HaloAurora(props: { mode: Accessor<"dark" | "light"> }) {
  let canvas!: HTMLCanvasElement
  createEffect(() => {
    const mode = props.mode()
    const ctx = canvas.getContext("2d")
    if (!ctx) return
    const motion = matchMedia("(prefers-reduced-motion: reduce)")
    const width = canvas.width
    const height = canvas.height
    let frame = 0
    let start = performance.now()
    let lastPaint = -Infinity
    const paint = (time: number) => {
      if (!motion.matches && !document.hidden) frame = requestAnimationFrame(paint)
      if (time - lastPaint < 32) return
      lastPaint = time
      const phase = motion.matches ? 0 : (time - start) * .00021
      ctx.fillStyle = mode === "light" ? "#dce8f2" : "#06101a"
      ctx.fillRect(0, 0, width, height)
      lights.forEach(([x, y, color, alpha], index) => {
        const cx = (x + Math.sin(phase * (1 + index * .3) + index) * .2) * width
        const cy = (y + Math.cos(phase * (.8 + index * .25) + index * 2) * .2) * height
        const gradient = ctx.createRadialGradient(cx, cy, 0, cx, cy, height * .75)
        gradient.addColorStop(0, `rgba(${color},${mode === "light" ? .6 : alpha})`)
        gradient.addColorStop(1, `rgba(${color},0)`)
        ctx.fillStyle = gradient
        ctx.fillRect(0, 0, width, height)
      })
    }
    const resume = () => {
      cancelAnimationFrame(frame)
      start = performance.now()
      lastPaint = -Infinity
      paint(start)
    }
    motion.addEventListener("change", resume)
    document.addEventListener("visibilitychange", resume)
    paint(start)
    onCleanup(() => {
      cancelAnimationFrame(frame)
      motion.removeEventListener("change", resume)
      document.removeEventListener("visibilitychange", resume)
    })
  })
  return <canvas ref={canvas} width={560} height={360} class="halo-aurora" aria-hidden="true" />
}

// Clear/Squircle maps exported by the ExodeUI painter. CSS adds the fallback frost and rim.
export function HaloLens() {
  return (
    <svg class="halo-lens-defs" width="0" height="0" aria-hidden="true">
      <filter id="halo-clear-squircle" x="0" y="0" width="1" height="1" color-interpolation-filters="sRGB">
        <feImage href="/assets/halo/exode-squircle-map.png" preserveAspectRatio="none" result="glass" />
        <feDisplacementMap in="SourceGraphic" in2="glass" scale={14} xChannelSelector="R" yChannelSelector="G" />
      </filter>
    </svg>
  )
}

export function HaloOrb(props: { size: number; active?: boolean }) {
  return <i class="halo-orb" classList={{ "is-active": props.active }} style={{ "--orb-size": `${props.size}px` }} aria-hidden="true" />
}

export function HaloIcon(props: { path: string }) {
  return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d={props.path} /></svg>
}

export const haloIcons = {
  today: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v2M12 20v2M2 12h2M20 12h2M5.6 5.6l1.4 1.4M17 17l1.4 1.4M5.6 18.4L7 17M17 7l1.4-1.4",
  runs: "M7 4.5l12 7.5-12 7.5z",
  agents: "M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM19 16v4M17 18h4",
  memory: "M4 7c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 7v5c0 1.7 3.6 3 8 3s8-1.3 8-3V7M4 12v5c0 1.7 3.6 3 8 3s8-1.3 8-3v-5",
  skills: "M13 2L4 14h7l-1 8 9-12h-7z",
  dark: "M20 14.5A8 8 0 019.5 4 8 8 0 1020 14.5z",
  light: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2v2M12 20v2M2 12h2M20 12h2",
  arrow: "M5 12h14M13 6l6 6-6 6",
  plus: "M12 5v14M5 12h14",
  stop: "M7 7h10v10H7z",
  rail: "M4 5h16v14H4zM9 5v14",
  inspector: "M4 5h16v14H4zM15 5v14",
  check: "M5 12.5l4.5 4.5L19 7.5",
}
