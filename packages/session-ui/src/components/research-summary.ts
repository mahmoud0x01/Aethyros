// Deterministically excerpt the real report; do not generate a second summary.
export function researchSummary(output: unknown) {
  if (typeof output !== "string" || !output.trim()) return
  const report = /<task_result>([\s\S]*?)<\/task_result>/.exec(output)?.[1] ?? output
  const text = report.replace(/<task_metadata>[\s\S]*?<\/task_metadata>/g, "").trim()
  const lines = text.split("\n").map((line) => line.trim())
  const heading = lines.findIndex((line) =>
    /^(?:#{1,6}\s*)?(?:\*\*)?(?:key\s+|important\s+)?findings(?:\*\*)?:?$/i.test(line),
  )
  const remaining = heading < 0 ? lines : lines.slice(heading + 1)
  const next = heading < 0 ? -1 : remaining.findIndex((line) => /^#{1,6}\s/.test(line))
  const section = next < 0 ? remaining : remaining.slice(0, next)
  const bullets = section.flatMap((line) => {
    const match = /^(?:[-*•]|\d{1,2}[.)])\s+(.+)$/.exec(line)
    return match ? [match[1]] : []
  })
  const paragraphs = section.filter((line) => line && !/^#|^task_id:|^<|^```/.test(line))
  const items = (bullets.length ? bullets : paragraphs)
    .map((line) => {
      const clean = line
        .replace(/`([^`]+)`/g, "$1")
        .replace(/\*\*([^*]+)\*\*/g, "$1")
        .trim()
      const refs = [
        ...new Set(
          clean.match(
            /[\w./-]+\.(?:ts|tsx|js|jsx|mjs|cjs|json|jsonc|css|scss|html|md|py|go|rs|yml|yaml|toml|sql|sh)(?::\d+(?:-\d+)?)?/g,
          ) ?? [],
        ),
      ].slice(0, 3)
      return { text: clean.length > 180 ? clean.slice(0, 179).trimEnd() + "…" : clean, refs }
    })
    .filter((item) => item.text)
  if (!items.length) return
  return { total: items.length, items: items.slice(0, 4) }
}
