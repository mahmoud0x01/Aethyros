import type { ToolPart } from "@opencode-ai/sdk/v2"
import stripAnsi from "strip-ansi"

export function threadTool(part: ToolPart) {
  const name = part.tool.replace(/^filesystem_/, "")
  const kind = /^(edit|write|patch|apply_patch|edit_file|write_file|move_file|create_directory)$/.test(name)
    ? "edit"
    : /^(bash|shell)$/.test(name)
      ? "run"
      : /^(grep|glob|search_files|websearch|codesearch|webfetch)$/.test(name)
        ? "search"
        : /^(read|read_file|read_text_file|read_multiple_files|list|list_directory|directory_tree|get_file_info)/.test(
              name,
            )
          ? "read"
          : undefined
  const input = part.state.input
  const target = [
    input.filePath,
    input.path,
    input.command,
    input.pattern,
    input.query,
    input.url,
    input.description,
  ].find((value): value is string => typeof value === "string" && !!value)
  const metadata = "metadata" in part.state ? part.state.metadata : undefined
  const raw =
    typeof metadata?.diff === "string"
      ? metadata.diff
      : part.state.status === "completed" && kind === "edit"
        ? part.state.output
        : ""
  const diff = stripAnsi(raw.slice(0, 16000))
    .split("\n")
    .filter((line) => /^[+-]/.test(line) && !/^(---|\+\+\+)/.test(line))
    .slice(0, 12)
  const output =
    part.state.status === "completed" ? part.state.output : part.state.status === "error" ? part.state.error : ""
  const result = stripAnsi(output.slice(0, 2000))
    .split("\n")
    .find((line) => line.trim() && !line.startsWith("<"))
    ?.trim()
    .slice(0, 160)
  return {
    kind,
    target,
    diff,
    result,
    special: !kind,
    done: part.state.status === "completed" && metadata?.background !== true,
  }
}

export function workDuration(parts: ToolPart[]) {
  const times = parts.flatMap((part) => ("time" in part.state ? [part.state.time] : []))
  const starts = times.map((time) => time.start)
  const ends = times.flatMap((time) => ("end" in time ? [time.end] : []))
  if (!starts.length || !ends.length) return
  return Math.max(0, Math.max(...ends) - Math.min(...starts))
}
