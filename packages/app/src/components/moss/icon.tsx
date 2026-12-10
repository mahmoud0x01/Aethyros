const paths = {
  panelLeft: "M3 4h18v16H3ZM9 4v16m5-12-3 4 3 4",
  panelRight: "M3 4h18v16H3ZM15 4v16m-5-12 3 4-3 4",
  plus: "M12 5v14M5 12h14",
  up: "m6 12 6-6 6 6M12 6v13",
  chev: "m9 5 7 7-7 7",
  check: "m5 12 4 4L19 6",
  x: "m6 6 12 12M6 18 18 6",
  play: "m8 5 11 7-11 7Z",
  pause: "M8 5v14M16 5v14",
  stop: "M6 6h12v12H6Z",
  replay: "M3 10a9 9 0 1 1 2 9M3 4v6h6",
  next: "m6 5 9 7-9 7ZM19 5v14",
  brain: "M12 18v-12M12 7C9 1 3 6 5 10 0 12 4 18 7 17c1 5 5 4 5 1M12 7c3-6 9-1 7 3 5 2 1 8-2 7-1 5-5 4-5 1",
  bot: "M8 4h8M12 2v2M5 7h14v13H5ZM2 11v5M22 11v5M9 12h.01M15 12h.01M9 16h6",
  file: "M14 2H5v20h14V7ZM14 2v6h5M8 12h8M8 16h6",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14m5-2 5 5",
  terminal: "m4 6 6 6-6 6M13 18h7",
  edit: "m16 3 5 5-12 12-6 1 1-6ZM13 6l5 5",
  branch: "M6 3v12a4 4 0 0 0 8 0V9M14 9l-3-3m3 3 3-3M6 3a2 2 0 1 0 0 .01",
  copy: "M9 9h12v12H9ZM15 5V3H3v12h2",
  link: "M14 3h7v7M21 3 10 14M11 3H3v18h18v-8",
  shield: "m12 2 9 4v6c0 5-9 10-9 10S3 17 3 12V6ZM8 12l3 3 5-6",
  clock: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18m0 4v5l3 2",
  globe: "M3 12h18M12 3c7 6 7 12 0 18-7-6-7-12 0-18M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18",
  alert: "m12 3 10 18H2ZM12 8v6M12 17h.01",
  layers: "m12 3 10 5-10 5L2 8ZM2 12l10 5 10-5M2 16l10 5 10-5",
  folder: "M3 5h7l2 3h9v12H3Z",
  paperclip: "m8 13 7-7a3 3 0 0 1 4 4l-9 9a5 5 0 0 1-7-7l9-9",
  spark: "m12 3 2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5Z",
} as const

export type MossIconName = keyof typeof paths
export function MossIcon(props: { name: MossIconName; class?: string }) {
  return (
    <svg class={`ico ${props.class ?? ""}`} viewBox="0 0 24 24" aria-hidden="true">
      <path d={paths[props.name]} />
    </svg>
  )
}
