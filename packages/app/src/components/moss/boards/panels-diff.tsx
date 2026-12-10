// wave-2 owner: panels — moss review diff strip renderer.
//
// Renders a unified patch string into the mock's `.diff` mono strip:
// add rows get `.a`, deletion rows (and hunk headers, exactly like the mock's
// markup which styles `@@` lines with `.d`) get `.d`, context lines stay base.
// No fabricated hunks: callers may pass counts-only views when no patch exists.
import { createMemo, For } from "solid-js"

type DiffLine = { text: string; kind: "a" | "d" | "" }

function classifyDiffLine(line: string): "a" | "d" | "" {
  if (line.startsWith("@@")) return "d"
  if (line.startsWith("+") && !line.startsWith("+++")) return "a"
  if (line.startsWith("-") && !line.startsWith("---")) return "d"
  return ""
}

function parsePatch(patch: string): DiffLine[] {
  return patch
    .split("\n")
    .filter((line) => line.length > 0)
    .map((line) => ({ text: line, kind: classifyDiffLine(line) }))
}

export function DiffStrip(props: { patch?: string | undefined }) {
  return <DiffLines diff={props.patch} />
}

function DiffLines(props: { diff?: string | undefined }) {
  const lines = createMemo(() => (typeof props.diff === "string" ? parsePatch(props.diff) : []))
  return (
    <div class="diff">
      <For each={lines()}>
        {(entry) => <div classList={{ a: entry.kind === "a", d: entry.kind === "d" }}>{entry.text}</div>}
      </For>
    </div>
  )
}
