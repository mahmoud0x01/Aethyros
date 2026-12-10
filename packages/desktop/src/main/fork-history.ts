import { existsSync } from "node:fs"
import { DatabaseSync } from "node:sqlite"

const historyTables = ["message", "part", "session_message", "session_input", "session_context_epoch", "todo", "event"]

// Copy only missing conversations, including their durable events. Existing
// destination IDs win: never replace chats or combine divergent event sequences.
export function mergeForkHistory(source: string, destination: string) {
  if (source === destination || !existsSync(source) || !existsSync(destination)) return 0
  const db = new DatabaseSync(destination)
  try {
    db.exec("PRAGMA foreign_keys=ON; PRAGMA busy_timeout=5000; PRAGMA cache_size=-8192;")
    db.prepare("ATTACH DATABASE ? AS previous").run(`file:${source}?mode=ro`)
    for (const table of ["project", "project_directory", "workspace", "session", "event_sequence", ...historyTables]) {
      const current = db
        .prepare(`PRAGMA main.table_info("${table}")`)
        .all()
        .map((row) => row.name)
      const previous = db
        .prepare(`PRAGMA previous.table_info("${table}")`)
        .all()
        .map((row) => row.name)
      if (!current.length || JSON.stringify(current) !== JSON.stringify(previous)) {
        throw new Error(`Cannot merge incompatible history table: ${table}`)
      }
    }
    db.exec("BEGIN IMMEDIATE")
    try {
      db.exec(`CREATE TEMP TABLE incoming AS
        SELECT source.id FROM previous.session source LEFT JOIN main.session target ON target.id=source.id
        WHERE target.id IS NULL;`)
      const count = Number(db.prepare("SELECT count(*) AS count FROM incoming").get()?.count ?? 0)
      if (count) {
        for (const table of ["project", "project_directory", "workspace"]) {
          db.exec(`INSERT INTO main."${table}" SELECT * FROM previous."${table}" WHERE true ON CONFLICT DO NOTHING`)
        }
        db.exec("INSERT INTO main.session SELECT * FROM previous.session WHERE id IN (SELECT id FROM incoming)")
        db.exec(
          "INSERT INTO main.event_sequence SELECT * FROM previous.event_sequence WHERE aggregate_id IN (SELECT id FROM incoming)",
        )
        for (const table of historyTables) {
          const key = table === "event" ? "aggregate_id" : "session_id"
          db.exec(
            `INSERT INTO main."${table}" SELECT * FROM previous."${table}" WHERE "${key}" IN (SELECT id FROM incoming)`,
          )
        }
      }
      if (count && db.prepare("PRAGMA foreign_key_check").get()) {
        throw new Error("Merged history failed its reference check")
      }
      db.exec("COMMIT")
      return count
    } catch (error) {
      db.exec("ROLLBACK")
      throw error
    }
  } finally {
    db.close()
  }
}

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}

// Import local project navigation only, preserving credentials and v2 settings.
export function mergeForkProjects(current: unknown, previous: unknown) {
  const target = record(current)
  const source = record(previous)
  const targetProjects = record(target.projects)
  const sourceProjects = record(source.projects)
  const open = Array.isArray(targetProjects.local) ? targetProjects.local : []
  const incoming = Array.isArray(sourceProjects.local) ? sourceProjects.local : []
  const seen = new Set(open.map((project) => record(project).worktree))
  const projects = [
    ...open,
    ...incoming.filter((project) => {
      const path = record(project).worktree
      if (typeof path !== "string" || seen.has(path)) return false
      seen.add(path)
      return true
    }),
  ]
  const targetClosed = record(target.recentlyClosed)
  const sourceClosed = record(source.recentlyClosed)
  const closed = Array.isArray(targetClosed.local) ? targetClosed.local : []
  const oldClosed = Array.isArray(sourceClosed.local) ? sourceClosed.local : []
  const last = record(target.lastProject)
  const oldLast = record(source.lastProject)
  return {
    ...target,
    projects: { ...targetProjects, local: projects },
    lastProject: {
      ...last,
      ...(typeof last.local !== "string" && typeof oldLast.local === "string" ? { local: oldLast.local } : {}),
    },
    recentlyClosed: {
      ...targetClosed,
      local: [...new Set([...closed, ...oldClosed])].filter((path) => typeof path === "string" && !seen.has(path)),
    },
  }
}
