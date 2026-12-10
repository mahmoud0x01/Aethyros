import { describe, expect, test } from "bun:test"
import { researchSummary } from "./research-summary"

describe("real researcher report excerpts", () => {
  test("prefers findings to introductory checklists and stops at the next heading", () => {
    const report =
      "- Intro checklist\n## Findings\n- Actual behavior in src/app.ts:12\n- Second finding\n## Recommendations\n- A proposed change"
    expect(researchSummary(report)?.items.map((item) => item.text)).toEqual([
      "Actual behavior in src/app.ts:12",
      "Second finding",
    ])
    expect(researchSummary(report)?.items[0].refs).toEqual(["src/app.ts:12"])
  })
  test("shows an unstructured real report without exposing task metadata", () => {
    expect(
      researchSummary(
        "task_id: ses_test\n<task_result>6 × 7 equals 42.</task_result>\n<task_metadata>session_id: private</task_metadata>",
      )?.items,
    ).toEqual([{ text: "6 × 7 equals 42.", refs: [] }])
  })
  test("counts all findings but bounds displayed rows and excerpt length", () => {
    const report = Array.from({ length: 6 }, (_, i) => "- Finding " + i + " " + "x".repeat(300)).join("\n")
    const result = researchSummary(report)!
    expect(result.total).toBe(6)
    expect(result.items).toHaveLength(4)
    expect(result.items.every((item) => item.text.length <= 180)).toBe(true)
  })
  test("empty or non-text output does not invent findings", () => {
    expect(researchSummary(undefined)).toBeUndefined()
    expect(researchSummary(" ")).toBeUndefined()
  })
})

test("preserves multiplication operators while removing inline Markdown markers", () => {
  expect(researchSummary("- 6*7 equals **42** in `math.ts:7`")?.items).toEqual([
    { text: "6*7 equals 42 in math.ts:7", refs: ["math.ts:7"] },
  ])
})
