# Aethyros · notes for agents and contributors

Aethyros is a desktop AI agent: a worker model does the user's task with real tools while Aethyros, a second model,
supervises it, steps in and learns. Read the [README](README.md), the [developer guide](docs/aethyros/README.md) and the
[architecture](docs/aethyros/ARCHITECTURE.md) before changing anything.

## Where things are

| Path | What |
| --- | --- |
| `packages/aethyros/` | The Aethyros service (Python): turns, the brain, rules, memory, the trace, the Linux host. |
| `packages/desktop-native/` | The macOS app (SwiftUI). |
| `packages/desktop-linux/` | The Linux app (web interface, Tauri window, AppImage). |
| `packages/opencode/`, `packages/core/`, … | The Aethyros Engine (TypeScript, Bun). |
| `packages/desktop/` | Builds the engine sidecar the apps run. |

## Rules

- **Verify, don't assume.** Run the tests and look at the running app before saying something works. Report results
  exactly, and never present a failed or partial run as a success.
- **The trace is the record.** The apps show only what the service writes to a turn's trace. Change behavior in the
  service; change presentation in both apps (`AethyrosLive.swift` and `ui/live.js` read the same events).
- **Keep the task contract in step:** `packages/aethyros/aethyros/contracts.py`, the macOS app's `AethyrosChat.swift`
  and the Linux interface's `ui/app.js`.
- **Every model call goes through the engine**, never to a provider directly. Provider keys live only in the engine's
  credential store.
- **Internal names stay stable:** database tables (`aethyros_*`), environment variables (`AETHYROS_*`), the Python
  package and the engine's package names. Do not rename them without a migration.
- Do not edit applied SQL migrations (`aethyros/*.sql`): the service checks their hashes. Add a new one instead.

## Branches, commits and pull requests

- The default branch is `main`. Use short branch names of at most three words, separated by hyphens.
- Use conventional commit messages and PR titles: `type(scope): summary`, with types `feat`, `fix`, `docs`, `chore`,
  `refactor` and `test`, and the affected package as the scope when it helps (`service`, `macos`, `linux`, `engine`).

## Linux build for each macOS release

- Whenever you prepare or commit a new Aethyros macOS release build, build the x86_64 Linux AppImage from the same
  source commit on the free standard `ubuntu-24.04` runner in the public `mahmoud0x01/Aethyros` repository.
- Use [Aethyros Linux AppImage](.github/workflows/aethyros-linux.yml). Pushing the release's `v*` tag starts the build.
  To build before tagging, dispatch the workflow with the full SHA of the release commit already pushed to GitHub.
  GitHub requires the workflow on the default branch before it accepts manual dispatches. From the release checkout,
  use the existing `gh` CLI or do the same in the GitHub Actions page.

  ```bash
  gh workflow run aethyros-linux.yml --repo mahmoud0x01/Aethyros -f release_sha="$(git rev-parse HEAD)"
  ```

- For an authorized public release, create a GitHub draft targeting the full release SHA, then dispatch with both
  `release_sha` and `release_tag`. The standard GitHub runners build both packages and attach them and `SHA256SUMS`
  directly to the draft. Verify all three assets before publishing the release.
- Watch the run in Actions or with `gh run watch --exit-status`. Verify it succeeded and the artifact name contains
  the macOS release commit SHA. Report the run or artifact link. GitHub keeps the AppImage for seven days. Download
  it directly to a Linux machine if testing is needed.
- Keep this Linux build entirely off the local Mac. Do not run `packages/desktop-linux/build.sh` there, install or
  download Linux build dependencies, images or toolchains there, start a local Linux VM or container for this build,
  or download the AppImage there. If GitHub cannot build it, report the blocker and keep the build remote. The local
  macOS release build can proceed as usual.

## Style Guide

### General Principles

- Keep things in one function unless composable or reusable
- Do not extract single-use helpers preemptively. Inline the logic at the call site unless the helper is reused, hides a genuinely complex boundary, or has a clear independent name that improves the caller.
- Avoid `try`/`catch` where possible
- Avoid using the `any` type
- Use Bun APIs when possible, like `Bun.file()`
- Rely on type inference when possible; avoid explicit type annotations or interfaces unless necessary for exports or clarity
- Prefer functional array methods (flatMap, filter, map) over for loops; use type guards on filter to maintain type inference downstream
- In `src/config`, follow the existing self-export pattern at the top of the file (for example `export * as ConfigAgent from "./agent"`) when adding a new config module.
- In Effect generators, bind services to named variables before calling methods. Do not use nested service yields such as `yield* (yield* Foo.Service).bar()`.

Reduce total variable count by inlining when a value is only used once.

```ts
// Good
const journal = await Bun.file(path.join(dir, "journal.json")).json()

// Bad
const journalPath = path.join(dir, "journal.json")
const journal = await Bun.file(journalPath).json()
```

### Destructuring

Avoid unnecessary destructuring. Use dot notation to preserve context.

```ts
// Good
obj.a
obj.b

// Bad
const { a, b } = obj
```

### Imports

- Never alias imports. Do not use `import { foo as bar } from "..."` or renamed imports like `resolve as pathResolve`.
- Never use star imports. Do not use `import * as Foo from "..."` or `import type * as Foo from "..."`.
- If a namespace-style value is needed, import the module's own exported namespace by name, for example `import { Project } from "@opencode-ai/core/project"`, then reference `Project.ID`.
- Prefer dynamic imports for heavy modules that are only needed in selected code paths, especially in startup-sensitive entrypoints. Destructure dynamic import bindings near the top of the narrowest scope that needs them so they read like normal imports. Avoid inline chains such as `await import("./module").then((mod) => mod.value())` or `(await import("./module")).value()`. Keep branch-specific imports inside the branch that needs them to preserve lazy loading.

### Variables

Prefer `const` over `let`. Use ternaries or early returns instead of reassignment.

```ts
// Good
const foo = condition ? 1 : 2

// Bad
let foo
if (condition) foo = 1
else foo = 2
```

### Control Flow

Avoid `else` statements. Prefer early returns.

```ts
// Good
function foo() {
  if (condition) return 1
  return 2
}

// Bad
function foo() {
  if (condition) return 1
  else return 2
}
```

### Complex Logic

When a function has several validation branches or supporting details, make the main function read as the happy path and move supporting details into small helpers below it.

```ts
// Good
export function loadThing(input: unknown) {
  const config = requireConfig(input)
  const metadata = readMetadata(input)
  return createThing({ config, metadata })
}

function requireConfig(input: unknown) {
  ...
}
```

- Keep helpers close to the code they support, below the main export when that improves readability.
- Do not over-abstract simple expressions into many single-use helpers; extract only when it names a real concept like `requireConfig` or `readMetadata`.
- Do not return `Effect` from helpers unless they actually perform effectful work. Synchronous parsing, validation, and option building should stay synchronous.
- Prefer Effect schema helpers such as `Schema.UnknownFromJsonString` and `Schema.decodeUnknownOption` over manual `JSON.parse` wrapped in `Effect.try` when parsing untrusted JSON strings.
- Add comments for non-obvious constraints and surprising behavior, not for obvious assignments or control flow.

### Schema Definitions (Drizzle)

Use snake_case for field names so column names don't need to be redefined as strings.

```ts
// Good
const table = sqliteTable("session", {
  id: text().primaryKey(),
  project_id: text().notNull(),
  created_at: integer().notNull(),
})

// Bad
const table = sqliteTable("session", {
  id: text("id").primaryKey(),
  projectID: text("project_id").notNull(),
  createdAt: integer("created_at").notNull(),
})
```

## Testing

- Avoid mocks as much as possible, you shouldn't be using globalThis.\* at all unless it's the only option.
- Test actual implementation, do not duplicate logic into tests
- Tests cannot run from repo root (guard: `do-not-run-tests-from-root`); run from package dirs like `packages/opencode`.

## Type Checking

- Always run `bun typecheck` from package directories (e.g., `packages/opencode`), never `tsc` directly.

## V2 Session Core

- Keep durable prompt admission separate from model execution. `SessionV2.prompt(...)` admits one durable `session_input` row before scheduling advisory `SessionExecution.wake(sessionID)` unless `resume: false` requests admit-only behavior. The serialized runner promotes admitted inputs into visible user messages at safe boundaries.
- Reusing a Session ID adopts the existing Session. Reusing a prompt message ID reconciles an exact retry only when Session, prompt, and delivery mode match; conflicting reuse fails. Historical projected prompts lazily synthesize promoted inbox records during exact retry.
- Keep `SessionExecution` process-global and Session-ID based. Its local implementation owns the process-local Session coordinator and discovers placement through `SessionStore` plus `LocationServiceMap.get(session.location)` only when a drain starts; no layer should take a Session ID. V2 interruption targets the active process-local ownership chain for that Session; idle or missing interruption is a no-op.
- Keep `SessionRunner`, model resolution, tool registry, permissions, and filesystem Location-scoped. Omitted `Location.workspaceID` means implicit-local placement; explicit workspace identity remains reserved for future placement semantics.
- Preserve one explicit `llm.stream(request)` call per provider turn and reload projected history before durable continuation. Do not bridge through legacy `SessionPrompt.loop(...)` or delegate orchestration to an in-memory tool loop.
- Keep local Session drains process-local until clustering is implemented. `SessionRunCoordinator` joins explicit same-Session resumes, coalesces prompt wakeups, and allows different Sessions to run concurrently. Advisory wakes drain eligible durable inbox rows only; post-crash continuation recovery requires a separate explicit design before it may retry provider work. A drain has no durable identity or transcript boundary.
- Keep delivery vocabulary explicit. Prompts steer by default and promote at the next safe provider-turn boundary while the current drain requires continuation. An explicit `queue` input remains pending until the Session would otherwise become idle; promote one queued input at that boundary, then reevaluate continuation before promoting another. Promoting any new user input resets the selected agent's provider-turn allowance; a batch of steers resets it once.
- Keep EventV2 replay owner claims separate from clustered Session execution ownership.
- Keep the System Context algebra, registry, and built-ins in `src/system-context`; keep Context Source producers with their observed domains, and keep Session History selection plus Context Epoch persistence Session-owned.
