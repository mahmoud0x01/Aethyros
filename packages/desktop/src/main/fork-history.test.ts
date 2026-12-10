import { test } from "node:test"
import { strictEqual, deepStrictEqual, throws } from "node:assert"
import { DatabaseSync } from "node:sqlite"
import { mkdtempSync, rmSync, readFileSync } from "node:fs"
import { tmpdir } from "node:os"
import { join } from "node:path"
import { mergeForkHistory, mergeForkProjects } from "./fork-history.ts"

function fixture() {
  const dir = mkdtempSync(join(tmpdir(), "fork-history-test-"))
  const source = join(dir, "v2.db")
  const destination = join(dir, "shared.db")
  for (const name of [source, destination]) {
    const db = new DatabaseSync(name)
    db.exec(`PRAGMA foreign_keys=ON;
      CREATE TABLE project(id TEXT PRIMARY KEY,worktree TEXT);
      CREATE TABLE project_directory(project_id TEXT,directory TEXT,PRIMARY KEY(project_id,directory));
      CREATE TABLE workspace(id TEXT PRIMARY KEY,project_id TEXT REFERENCES project(id));
      CREATE TABLE session(id TEXT PRIMARY KEY,project_id TEXT REFERENCES project(id),time_updated INTEGER);
      CREATE TABLE event_sequence(aggregate_id TEXT PRIMARY KEY,seq INTEGER);
      CREATE TABLE message(id TEXT PRIMARY KEY,session_id TEXT REFERENCES session(id),data TEXT);
      CREATE TABLE part(id TEXT PRIMARY KEY,message_id TEXT REFERENCES message(id),session_id TEXT REFERENCES session(id),data TEXT);
      CREATE TABLE event(id TEXT PRIMARY KEY,aggregate_id TEXT REFERENCES event_sequence(aggregate_id),seq INTEGER,data TEXT);
      INSERT INTO project VALUES ('p','/public');
      INSERT INTO session VALUES ('existing','p',100);
      INSERT INTO event_sequence VALUES ('existing',0);
      INSERT INTO message VALUES ('existing-message','existing','preserve');`)
    for (const table of ["session_message", "session_input", "session_context_epoch", "todo"]) {
      db.exec(`CREATE TABLE ${table}(id TEXT PRIMARY KEY,session_id TEXT REFERENCES session(id))`)
    }
    db.close()
  }
  return { source, destination, dispose: () => rmSync(dir, { recursive: true, force: true }) }
}

test("merges whole missing conversations and preserves both existing destination and source", () => {
  const files = fixture()
  try {
    const source = new DatabaseSync(files.source)
    source.exec(`UPDATE message SET data='different source' WHERE id='existing-message';
      INSERT INTO session VALUES ('new','p',200);
      INSERT INTO message VALUES ('new-message','new','hello');
      INSERT INTO part VALUES ('new-part','new-message','new','answer');
      INSERT INTO event_sequence VALUES ('new',1);
      INSERT INTO event VALUES ('event-new','new',1,'durable');`)
    source.close()
    const before = readFileSync(files.source)
    strictEqual(mergeForkHistory(files.source, files.destination), 1)
    const target = new DatabaseSync(files.destination)
    strictEqual(target.prepare("SELECT data FROM message WHERE id='existing-message'").get()?.data, "preserve")
    strictEqual(target.prepare("SELECT data FROM part WHERE id='new-part'").get()?.data, "answer")
    strictEqual(target.prepare("SELECT seq FROM event_sequence WHERE aggregate_id='new'").get()?.seq, 1)
    strictEqual(target.prepare("SELECT data FROM event WHERE id='event-new'").get()?.data, "durable")
    strictEqual(target.prepare("PRAGMA foreign_key_check").get(), undefined)
    target.close()
    deepStrictEqual(readFileSync(files.source), before)
    strictEqual(mergeForkHistory(files.source, files.destination), 0)
  } finally {
    files.dispose()
  }
})

test("rolls back an ID collision without leaving a half-imported chat", () => {
  const files = fixture()
  try {
    const source = new DatabaseSync(files.source)
    source.exec("INSERT INTO session VALUES ('new','p',200); INSERT INTO message VALUES ('collision','new','source');")
    source.close()
    const target = new DatabaseSync(files.destination)
    target.exec("INSERT INTO message VALUES ('collision','existing','target');")
    throws(() => mergeForkHistory(files.source, files.destination))
    strictEqual(target.prepare("SELECT id FROM session WHERE id='new'").get(), undefined)
    strictEqual(target.prepare("SELECT data FROM message WHERE id='collision'").get()?.data, "target")
    target.close()
  } finally {
    files.dispose()
  }
})

test("imports local project history while preserving credentials, current ordering and v2 settings", () => {
  const current = {
    list: ["preserve-server"],
    projects: { local: [{ worktree: "/current", expanded: false }] },
    lastProject: { local: "/current" },
  }
  const old = {
    list: ["do-not-copy"],
    projects: {
      local: [
        { worktree: "/current", expanded: true },
        { worktree: "/old", expanded: true },
      ],
    },
    lastProject: { local: "/old", remote: "/remote" },
    recentlyClosed: { local: ["/closed", "/old"] },
  }
  const result = mergeForkProjects(current, old)
  deepStrictEqual(result.list, current.list)
  deepStrictEqual(result.projects.local, [
    { worktree: "/current", expanded: false },
    { worktree: "/old", expanded: true },
  ])
  deepStrictEqual(result.lastProject, { local: "/current" })
  deepStrictEqual(result.recentlyClosed.local, ["/closed"])
  deepStrictEqual(mergeForkProjects(result, old), result)
})
