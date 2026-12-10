import { InstallationChannel } from "@opencode-ai/core/installation/version"
import { afterEach, describe, expect, test } from "bun:test"
import { SessionV1 } from "@opencode-ai/core/v1/session"
import { Database } from "@opencode-ai/core/database/database"
import { LayerNode } from "@opencode-ai/core/effect/layer-node"
import { SessionProjector } from "@opencode-ai/core/session/projector"
import { Cause, Deferred, Effect, Exit, Fiber, Layer, Schema } from "effect"
import { Agent } from "../../src/agent/agent"
import { BackgroundJob } from "@/background/job"
import { EventV2Bridge } from "@/event-v2-bridge"
import { Config } from "@/config/config"
import { CrossSpawnSpawner } from "@opencode-ai/core/cross-spawn-spawner"
import { Ripgrep } from "@opencode-ai/core/ripgrep"
import { Session } from "@/session/session"
import type { SessionPrompt } from "../../src/session/prompt"
import { MessageID, PartID, SessionID } from "../../src/session/schema"
import { SessionRunState } from "@/session/run-state"
import { SessionStatus } from "@/session/status"

import {
  TaskTool,
  Parameters,
  parseSubagentModelInput,
  parseSubagentOverrideJson,
  parseSubagentSessionFile,
  readSessionOverride,
  readSubagentOverride,
  normalizeRoleEntry,
  normalizeRoleName,
  getRolePin,
  type TaskPromptOps,
} from "../../src/tool/task"
import { ConsultantDispositionTool } from "../../src/tool/consultant-disposition"
import { ConsultantGate } from "../../src/agent/consultant-gate"
import { saveSubagentModelFile } from "../../../desktop/src/main/subagent-model-store"
import { Provider } from "../../src/provider/provider"
import { Truncate } from "@/tool/truncate"
import { ToolRegistry } from "@/tool/registry"
import { RuntimeFlags } from "@/effect/runtime-flags"
import { disposeAllInstances } from "../fixture/fixture"
import { testEffect } from "../lib/effect"
import { ProviderV2 } from "@opencode-ai/core/provider"
import { ModelV2 } from "@opencode-ai/core/model"
import { FSUtil } from "@opencode-ai/core/fs-util"

afterEach(async () => {
  await disposeAllInstances()
})

const ref = {
  providerID: ProviderV2.ID.make("test"),
  modelID: ModelV2.ID.make("test-model"),
}

const layer = (flags: Partial<RuntimeFlags.Info> = {}) =>
  LayerNode.compile(
    LayerNode.group([
      Agent.node,
      BackgroundJob.node,
      EventV2Bridge.node,
      Config.node,
      CrossSpawnSpawner.node,
      Session.node,
      SessionProjector.node,
      SessionRunState.node,
      SessionStatus.node,
      Truncate.node,
      ToolRegistry.node,
      Database.node,
      RuntimeFlags.node,
      Ripgrep.node,
    ]),
    [[RuntimeFlags.node, RuntimeFlags.layer(flags)]],
  )

const it = testEffect(layer())
const background = testEffect(layer({ experimentalBackgroundSubagents: true }))

// Harness fix: TaskTool intentionally avoids adding FSUtil/Provider to its R channel
// (file read via serviceOption + Node fallback, Provider validation via serviceOption).
// So this layer stays minimal — no FSUtil.node / Provider.node needed — avoiding the
// previous fork's 18 Body-type errors. Subagent-override tests below run in this
// existing layer plus pure unit tests (no new services).

function defer<T>() {
  let resolve!: (value: T | PromiseLike<T>) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}

const seed = Effect.fn("TaskToolTest.seed")(function* (title = "Pinned") {
  const session = yield* Session.Service
  const chat = yield* session.create({ title })
  const user = yield* session.updateMessage({
    id: MessageID.ascending(),
    role: "user",
    sessionID: chat.id,
    agent: "build",
    model: ref,
    time: { created: Date.now() },
  })
  const assistant: SessionV1.Assistant = {
    id: MessageID.ascending(),
    role: "assistant",
    parentID: user.id,
    sessionID: chat.id,
    mode: "build",
    agent: "build",
    cost: 0,
    path: { cwd: "/tmp", root: "/tmp" },
    tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } },
    modelID: ref.modelID,
    providerID: ref.providerID,
    variant: "xhigh",
    time: { created: Date.now() },
  }
  yield* session.updateMessage(assistant)
  return { chat, assistant }
})

function stubOps(opts?: {
  onPrompt?: (input: SessionPrompt.PromptInput) => void
  text?: string
  error?: NonNullable<SessionV1.Assistant["error"]>
  toolError?: string
}): TaskPromptOps {
  return {
    cancel: () => Effect.void,
    resolvePromptParts: (template) => Effect.succeed([{ type: "text" as const, text: template }]),
    prompt: (input) =>
      Effect.sync(() => {
        opts?.onPrompt?.(input)
        return reply(input, opts?.text ?? "done", opts?.error, opts?.toolError)
      }),
  }
}

function reply(
  input: SessionPrompt.PromptInput,
  text: string,
  error?: NonNullable<SessionV1.Assistant["error"]>,
  toolError?: string,
): SessionV1.WithParts {
  const id = MessageID.ascending()
  return {
    info: {
      id,
      role: "assistant",
      parentID: input.messageID ?? MessageID.ascending(),
      sessionID: input.sessionID,
      mode: input.agent ?? "general",
      agent: input.agent ?? "general",
      cost: 0,
      path: { cwd: "/tmp", root: "/tmp" },
      tokens: { input: 0, output: 0, reasoning: 0, cache: { read: 0, write: 0 } },
      modelID: input.model?.modelID ?? ref.modelID,
      providerID: input.model?.providerID ?? ref.providerID,
      time: { created: Date.now() },
      finish: "stop",
      error,
    },
    parts: [
      {
        id: PartID.ascending(),
        messageID: id,
        sessionID: input.sessionID,
        type: "text",
        text,
      },
      ...(toolError
        ? [
            {
              id: PartID.ascending(),
              messageID: id,
              sessionID: input.sessionID,
              type: "tool" as const,
              tool: "read",
              callID: "call-1",
              state: {
                status: "error" as const,
                input: { filePath: "/external" },
                error: toolError,
                time: { start: Date.now(), end: Date.now() },
              },
            },
          ]
        : []),
    ],
  }
}

describe("tool.task", () => {
  it.instance(
    "description sorts subagents by name and is stable across calls",
    () =>
      Effect.gen(function* () {
        const agent = yield* Agent.Service
        const build = yield* agent.get("build")
        const registry = yield* ToolRegistry.Service
        const get = Effect.fnUntraced(function* () {
          const tools = yield* registry.tools({ ...ref, agent: build })
          return tools.find((tool) => tool.id === TaskTool.id)?.description ?? ""
        })
        const first = yield* get()
        const second = yield* get()

        expect(first).toBe(second)

        const alpha = first.indexOf("- alpha: Alpha agent")
        const explore = first.indexOf("- explore:")
        const general = first.indexOf("- general:")
        const zebra = first.indexOf("- zebra: Zebra agent")

        expect(alpha).toBeGreaterThan(-1)
        expect(explore).toBeGreaterThan(alpha)
        expect(general).toBeGreaterThan(explore)
        expect(zebra).toBeGreaterThan(general)
      }),
    {
      config: {
        agent: {
          zebra: {
            description: "Zebra agent",
            mode: "subagent",
          },
          alpha: {
            description: "Alpha agent",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance(
    "description hides denied subagents for the caller",
    () =>
      Effect.gen(function* () {
        const agent = yield* Agent.Service
        const build = yield* agent.get("build")
        const registry = yield* ToolRegistry.Service
        const description =
          (yield* registry.tools({ ...ref, agent: build })).find((tool) => tool.id === TaskTool.id)?.description ?? ""

        expect(description).toContain("- alpha: Alpha agent")
        expect(description).not.toContain("- zebra: Zebra agent")
      }),
    {
      config: {
        permission: {
          task: {
            "*": "allow",
            zebra: "deny",
          },
        },
        agent: {
          zebra: {
            description: "Zebra agent",
            mode: "subagent",
          },
          alpha: {
            description: "Alpha agent",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance("execute resumes an existing task session from task_id", () =>
    Effect.gen(function* () {
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const child = yield* sessions.create({ parentID: chat.id, title: "Existing child" })
      const tool = yield* TaskTool
      const def = yield* tool.init()
      let seen: SessionPrompt.PromptInput | undefined
      const promptOps = stubOps({ text: "resumed", onPrompt: (input) => (seen = input) })

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          task_id: child.id,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: { promptOps },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      const kids = yield* sessions.children(chat.id)
      expect(kids).toHaveLength(1)
      expect(kids[0]?.id).toBe(child.id)
      expect(result.metadata.sessionId).toBe(child.id)
      expect(result.output).toContain(`<task id="${child.id}" state="completed">`)
      expect(seen?.sessionID).toBe(child.id)
      expect(seen?.variant).toBe("xhigh")
    }),
  )

  it.instance("execute surfaces child errors with a resumable task_id", () =>
    Effect.gen(function* () {
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const exit = yield* def
        .execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: {
              promptOps: stubOps({
                text: "",
                error: new SessionV1.APIError({ message: "Network connection lost", isRetryable: false }).toObject(),
              }),
            },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        .pipe(Effect.exit)

      expect(Exit.isFailure(exit)).toBe(true)
      if (Exit.isSuccess(exit)) throw new Error("expected task failure")
      const child = (yield* sessions.children(chat.id))[0]
      expect(child).toBeDefined()
      const failure = Cause.squash(exit.cause)
      expect(failure).toBeInstanceOf(Error)
      if (!(failure instanceof Error)) throw new Error("expected Error defect")
      expect(failure.message).toBe(`Subagent failed (task_id: ${child?.id}): Network connection lost`)
    }),
  )

  it.instance("execute surfaces terminal child tool errors with a resumable task_id", () =>
    Effect.gen(function* () {
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const exit = yield* def
        .execute(
          {
            description: "inspect external directory",
            prompt: "read the external directory",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: {
              promptOps: stubOps({
                text: "I will inspect the directory.",
                toolError: "The user rejected permission to use this specific tool call.",
              }),
            },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        .pipe(Effect.exit)

      expect(Exit.isFailure(exit)).toBe(true)
      if (Exit.isSuccess(exit)) throw new Error("expected task failure")
      const child = (yield* sessions.children(chat.id))[0]
      const failure = Cause.squash(exit.cause)
      expect(failure).toBeInstanceOf(Error)
      if (!(failure instanceof Error)) throw new Error("expected Error defect")
      expect(failure.message).toBe(
        `Subagent failed (task_id: ${child?.id}): The user rejected permission to use this specific tool call.`,
      )
    }),
  )

  it.instance("execute asks by default and skips checks when bypassed", () =>
    Effect.gen(function* () {
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()
      const calls: unknown[] = []
      const promptOps = stubOps()

      const exec = (extra?: Record<string, any>) =>
        def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps, ...extra },
            messages: [],
            metadata: () => Effect.void,
            ask: (input) =>
              Effect.sync(() => {
                calls.push(input)
              }),
          },
        )

      yield* exec()
      yield* exec({ bypassAgentCheck: true })

      expect(calls).toHaveLength(1)
      expect(calls[0]).toEqual({
        permission: "task",
        patterns: ["general"],
        always: ["*"],
        metadata: {
          description: "inspect bug",
          subagent_type: "general",
        },
      })
    }),
  )

  it.instance("execute cancels child session when abort signal fires", () =>
    Effect.gen(function* () {
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()
      const ready = defer<SessionPrompt.PromptInput>()
      const cancelled = defer<SessionID>()
      const abort = new AbortController()
      const promptOps: TaskPromptOps = {
        cancel: (sessionID) =>
          Effect.sync(() => {
            cancelled.resolve(sessionID)
          }),
        resolvePromptParts: (template) => Effect.succeed([{ type: "text" as const, text: template }]),
        prompt: (input) =>
          Effect.promise(() => {
            ready.resolve(input)
            return cancelled.promise
          }).pipe(Effect.as(reply(input, "cancelled"))),
      }

      const fiber = yield* def
        .execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: abort.signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        .pipe(Effect.forkChild)

      const input = yield* Effect.promise(() => ready.promise)
      abort.abort()
      expect(yield* Effect.promise(() => cancelled.promise)).toBe(input.sessionID)

      const exit = yield* Fiber.await(fiber)
      expect(Exit.isSuccess(exit)).toBe(true)
    }),
  )

  it.instance("execute creates a child when task_id does not exist", () =>
    Effect.gen(function* () {
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()
      let seen: SessionPrompt.PromptInput | undefined
      const promptOps = stubOps({ text: "created", onPrompt: (input) => (seen = input) })

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          task_id: "ses_missing",
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: { promptOps },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      const kids = yield* sessions.children(chat.id)
      expect(kids).toHaveLength(1)
      expect(kids[0]?.id).toBe(result.metadata.sessionId)
      expect(result.metadata.sessionId).not.toBe("ses_missing")
      expect(result.output).toContain(`<task id="${result.metadata.sessionId}" state="completed">`)
      expect(seen?.sessionID).toBe(result.metadata.sessionId)
    }),
  )

  it.instance("prevents subagents from launching subagents by default", () =>
    Effect.gen(function* () {
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const child = yield* sessions.create({ parentID: chat.id, title: "child" })
      const nestedAssistant = yield* sessions.updateMessage({
        ...assistant,
        id: MessageID.ascending(),
        parentID: MessageID.ascending(),
        sessionID: child.id,
      })
      const tool = yield* TaskTool
      const def = yield* tool.init()
      let asked = false

      const exit = yield* def
        .execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: child.id,
            messageID: nestedAssistant.id,
            agent: "general",
            abort: new AbortController().signal,
            extra: { promptOps: stubOps() },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.sync(() => (asked = true)),
          },
        )
        .pipe(Effect.exit)

      expect(Exit.isFailure(exit)).toBe(true)
      expect(asked).toBe(false)
      expect(yield* sessions.children(child.id)).toHaveLength(0)
    }),
  )

  it.instance(
    "allows nested subagents up to the configured depth",
    () =>
      Effect.gen(function* () {
        const sessions = yield* Session.Service
        const { chat, assistant } = yield* seed()
        const child = yield* sessions.create({ parentID: chat.id, title: "child" })
        const nestedAssistant = yield* sessions.updateMessage({
          ...assistant,
          id: MessageID.ascending(),
          parentID: MessageID.ascending(),
          sessionID: child.id,
        })
        const tool = yield* TaskTool
        const def = yield* tool.init()

        const result = yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: child.id,
            messageID: nestedAssistant.id,
            agent: "general",
            abort: new AbortController().signal,
            extra: { promptOps: stubOps() },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )

        expect((yield* sessions.get(result.metadata.sessionId)).parentID).toBe(child.id)
      }),
    { config: { subagent_depth: 2 } },
  )

  it.instance(
    "execute shapes child permissions for task, todowrite, and primary tools",
    () =>
      Effect.gen(function* () {
        const sessions = yield* Session.Service
        const { chat, assistant } = yield* seed()
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ onPrompt: (input) => (seen = input) })

        const result = yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "reviewer",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )

        const child = yield* sessions.get(result.metadata.sessionId)
        expect(child.parentID).toBe(chat.id)
        expect(child.agent).toBe("reviewer")
        expect(child.permission).toEqual([
          {
            permission: "todowrite",
            pattern: "*",
            action: "deny",
          },
          {
            permission: "bash",
            pattern: "*",
            action: "deny",
          },
          {
            permission: "read",
            pattern: "*",
            action: "deny",
          },
        ])
        expect(seen?.tools).toBeUndefined()
      }),
    {
      config: {
        agent: {
          reviewer: {
            mode: "subagent",
            permission: {
              task: "allow",
            },
          },
        },
        experimental: {
          primary_tools: ["bash", "read"],
        },
      },
    },
  )

  it.instance("rejects background execution when the experiment is disabled", () =>
    Effect.gen(function* () {
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const exit = yield* def
        .execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
            background: true,
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps: stubOps() },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        .pipe(Effect.exit)

      expect(Exit.isFailure(exit)).toBe(true)
    }),
  )

  it.instance("promotes a running foreground task without restarting it", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()
      const ready = yield* Deferred.make<void>()
      const done = yield* Deferred.make<void>()
      const injected = yield* Deferred.make<SessionPrompt.PromptInput>()
      let runs = 0
      const promptOps: TaskPromptOps = {
        cancel: () => Effect.void,
        resolvePromptParts: (template) => Effect.succeed([{ type: "text" as const, text: template }]),
        prompt: (input) => {
          if (input.sessionID === chat.id) {
            return Deferred.succeed(injected, input).pipe(Effect.as(reply(input, "injected")))
          }
          return Effect.gen(function* () {
            runs += 1
            yield* Deferred.succeed(ready, undefined)
            yield* Deferred.await(done)
            return reply(input, "background done")
          })
        },
      }

      const fiber = yield* def
        .execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        .pipe(Effect.forkChild)

      yield* Deferred.await(ready)
      const job = (yield* jobs.list())[0]
      expect(job).toBeDefined()
      if (!job) throw new Error("task job not found")
      expect(job.metadata?.parentSessionId).toBe(chat.id)
      yield* jobs.promote(job.id)

      const result = yield* Fiber.join(fiber)
      expect(result.metadata.background).toBe(true)
      expect(result.output).toContain(`state="running"`)
      expect((yield* jobs.get(result.metadata.sessionId))?.status).toBe("running")
      expect(runs).toBe(1)

      yield* Deferred.succeed(done, undefined)
      expect((yield* jobs.wait({ id: result.metadata.sessionId })).info?.output).toBe("background done")
      expect((yield* Deferred.await(injected)).parts[0]?.type).toBe("text")
      expect(runs).toBe(1)
    }),
  )

  background.instance("execute launches background tasks without waiting for completion", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: {
            promptOps: {
              ...stubOps(),
              prompt: () => Effect.never,
            } satisfies TaskPromptOps,
          },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      const job = yield* jobs.get(result.metadata.sessionId)
      expect(result.metadata.background).toBe(true)
      expect(result.output).toContain(`state="running"`)
      expect(job?.status).toBe("running")
    }),
  )

  background.instance("background task completion waits for running updates", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()
      const first = defer<void>()
      const second = defer<void>()
      const updated = defer<SessionPrompt.PromptInput>()
      const injected = defer<SessionPrompt.PromptInput>()
      let prompts = 0
      const promptOps: TaskPromptOps = {
        ...stubOps(),
        prompt: (input) => {
          if (input.sessionID === chat.id) {
            injected.resolve(input)
            return Effect.succeed(reply(input, "done"))
          }
          prompts++
          if (prompts === 1) return Effect.promise(() => first.promise).pipe(Effect.as(reply(input, "first done")))
          updated.resolve(input)
          return Effect.promise(() => second.promise).pipe(Effect.as(reply(input, "second done")))
        },
      }
      const context = {
        sessionID: chat.id,
        messageID: assistant.id,
        agent: "build",
        abort: new AbortController().signal,
        extra: { promptOps },
        messages: [],
        metadata: () => Effect.void,
        ask: () => Effect.void,
      }

      const started = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        context,
      )
      const result = yield* def.execute(
        {
          description: "add investigation scope",
          prompt: "also inspect cancellation",
          subagent_type: "general",
          task_id: started.metadata.sessionId,
        },
        context,
      )

      expect(result.metadata.sessionId).toBe(started.metadata.sessionId)
      expect(result.metadata.background).toBe(true)
      expect(result.output).toContain("Background task updated")
      first.resolve()
      expect((yield* jobs.get(started.metadata.sessionId))?.status).toBe("running")
      expect((yield* Effect.promise(() => updated.promise)).parts).toEqual([
        { type: "text", text: "also inspect cancellation" },
      ])

      second.resolve()
      const waited = yield* jobs.wait({ id: started.metadata.sessionId, timeout: 1_000 })
      expect(waited.info?.status).toBe("completed")
      expect(waited.info?.output).toBe("second done")
      const notification = yield* Effect.promise(() => injected.promise)
      expect(notification.variant).toBe("xhigh")
      expect(notification.parts[0]?.type).toBe("text")
      if (notification.parts[0]?.type === "text") expect(notification.parts[0].text).toContain("second done")
    }),
  )

  background.instance("background tasks complete through the background job service", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: { promptOps: stubOps({ text: "background done" }) },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      const waited = yield* jobs.wait({ id: result.metadata.sessionId, timeout: 1_000 })
      expect(waited.timedOut).toBe(false)
      expect(waited.info?.status).toBe("completed")
      expect(waited.info?.output).toBe("background done")
    }),
  )

  background.instance("background task completion does not wait for the parent async prompt", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: {
            promptOps: {
              ...stubOps({ text: "background done" }),
              prompt: (input) =>
                input.sessionID === chat.id ? Effect.never : Effect.succeed(reply(input, "background done")),
            } satisfies TaskPromptOps,
          },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      const waited = yield* jobs.wait({ id: result.metadata.sessionId, timeout: 1_000 })
      expect(waited.timedOut).toBe(false)
      expect(waited.info?.status).toBe("completed")
    }),
  )

  background.instance("removing the parent session cancels running background tasks", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: {
            promptOps: {
              ...stubOps(),
              prompt: () => Effect.never,
            } satisfies TaskPromptOps,
          },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      yield* sessions.remove(chat.id)
      const waited = yield* jobs.wait({ id: result.metadata.sessionId, timeout: 1_000 })
      expect(waited.timedOut).toBe(false)
      expect(waited.info?.status).toBe("cancelled")
    }),
  )

  background.instance("removing the child task session cancels its running background task", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const sessions = yield* Session.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: {
            promptOps: {
              ...stubOps(),
              prompt: () => Effect.never,
            } satisfies TaskPromptOps,
          },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      yield* sessions.remove(result.metadata.sessionId)
      const waited = yield* jobs.wait({ id: result.metadata.sessionId, timeout: 1_000 })
      expect(waited.timedOut).toBe(false)
      expect(waited.info?.status).toBe("cancelled")
    }),
  )

  background.instance("cancelling the parent run cancels running background tasks", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const runState = yield* SessionRunState.Service
      const { chat, assistant } = yield* seed()
      const tool = yield* TaskTool
      const def = yield* tool.init()

      const result = yield* def.execute(
        {
          description: "inspect bug",
          prompt: "look into the cache key path",
          subagent_type: "general",
          background: true,
        },
        {
          sessionID: chat.id,
          messageID: assistant.id,
          agent: "build",
          abort: new AbortController().signal,
          extra: {
            promptOps: {
              ...stubOps(),
              prompt: () => Effect.never,
            } satisfies TaskPromptOps,
          },
          messages: [],
          metadata: () => Effect.void,
          ask: () => Effect.void,
        },
      )

      yield* runState.cancel(chat.id)
      const waited = yield* jobs.wait({ id: result.metadata.sessionId, timeout: 1_000 })
      expect(waited.timedOut).toBe(false)
      expect(waited.info?.status).toBe("cancelled")
    }),
  )

  it.instance("cancelling a child run cancels its own pre-runner task job", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const runState = yield* SessionRunState.Service
      const sessions = yield* Session.Service
      const { chat } = yield* seed()
      const child = yield* sessions.create({ parentID: chat.id, title: "child" })

      yield* jobs.start({
        id: child.id,
        type: "task",
        metadata: { parentSessionId: chat.id, sessionId: child.id },
        run: Effect.never,
      })

      yield* runState.cancel(child.id)

      expect((yield* jobs.get(child.id))?.status).toBe("cancelled")
    }),
  )

  it.instance("cancelling a parent run recursively cancels descendant background tasks", () =>
    Effect.gen(function* () {
      const jobs = yield* BackgroundJob.Service
      const runState = yield* SessionRunState.Service
      const sessions = yield* Session.Service
      const { chat } = yield* seed()
      const child = yield* sessions.create({ parentID: chat.id, title: "child" })
      const grandchild = yield* sessions.create({ parentID: child.id, title: "grandchild" })

      yield* jobs.start({
        id: child.id,
        type: "task",
        metadata: { parentSessionId: chat.id, sessionId: child.id },
        run: Effect.never,
      })
      yield* jobs.start({
        id: grandchild.id,
        type: "task",
        metadata: { parentSessionId: child.id, sessionId: grandchild.id },
        run: Effect.never,
      })

      yield* runState.cancel(chat.id)

      expect((yield* jobs.get(child.id))?.status).toBe("cancelled")
      expect((yield* jobs.get(grandchild.id))?.status).toBe("cancelled")
    }),
  )

  // --- Subagent model override (fork): input.model ?? file ?? agent.model ?? parent ---
  it.instance("uses input.model pin and drops parent variant", () =>
    Effect.gen(function* () {
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = "/tmp/opencode-test-no-such-file.json"
      try {
        const { chat, assistant } = yield* seed()
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "pinned", onPrompt: (input) => (seen = input) })
        const result = yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
            model: "test/pinned-model",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("pinned-model" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
        expect(result.metadata.model.providerID).toBe("test" as ProviderV2.ID)
        expect(result.metadata.model.modelID).toBe("pinned-model" as ModelV2.ID)
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
      }
    }),
  )

  it.instance("rejects malformed model with actionable error", () =>
    Effect.gen(function* () {
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = "/tmp/opencode-test-no-such-file.json"
      try {
        const { chat, assistant } = yield* seed()
        const tool = yield* TaskTool
        const def = yield* tool.init()
        const exit = yield* def
          .execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "general",
              model: "nope-without-slash",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps: stubOps() },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          .pipe(Effect.exit)
        expect(Exit.isFailure(exit)).toBe(true)
        if (Exit.isSuccess(exit)) throw new Error("expected failure")
        expect(String(Cause.squash(exit.cause))).toContain("provider/model")
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
      }
    }),
  )

  it.instance("empty model inherits parent model and variant", () =>
    Effect.gen(function* () {
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = "/tmp/opencode-test-no-such-file.json"
      try {
        const { chat, assistant } = yield* seed()
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "inherit", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
            model: "   ",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe(ref.providerID)
        expect(seen?.model?.modelID).toBe(ref.modelID)
        expect(seen?.variant).toBe("xhigh")
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
      }
    }),
  )

  it.instance("file override applies when no input pin", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(file, JSON.stringify({ model: { providerID: "test", modelID: "file-model" } })),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const { chat, assistant } = yield* seed()
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "file", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("file-model" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance("session pin wins over default pin (per-chat map)", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 1,
            default: { providerID: "test", modelID: "default-m" },
            sessions: { [chat.id]: { providerID: "test", modelID: "session-m" } },
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "session", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("session-m" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance("default pin applies when no session entry", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 1,
            default: { providerID: "test", modelID: "default-m" },
            sessions: { ses_other: { providerID: "test", modelID: "other-m" } },
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "default", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("default-m" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance("null session entry falls back to default", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 1,
            default: { providerID: "test", modelID: "default-m" },
            sessions: { [chat.id]: null },
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "default", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("default-m" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance("input.model wins over session + default pins", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 1,
            default: { providerID: "test", modelID: "default-m" },
            sessions: { [chat.id]: { providerID: "test", modelID: "session-m" } },
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "input", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
            model: "test/input-m",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("input-m" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance("other chat session pin is ignored (per-session isolation)", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 1,
            sessions: { ses_other: { providerID: "test", modelID: "other-m" } },
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "inherit", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe(ref.providerID)
        expect(seen?.model?.modelID).toBe(ref.modelID)
        expect(seen?.variant).toBe("xhigh")
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance("legacy model acts as default under versioned file", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 1,
            model: { providerID: "test", modelID: "legacy-m" },
            sessions: {},
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "legacy", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("legacy-m" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  // --- Per-role subagent pins (fork): session.role > session.global > default.role > default.global ---
  it.instance(
    "role-split: session role wins over session global, default role, default global",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 2,
              default: {
                global: { providerID: "test", modelID: "default-global" },
                roles: { researcher: { providerID: "test", modelID: "default-researcher" } },
              },
              sessions: {
                [chat.id]: {
                  global: { providerID: "test", modelID: "session-global" },
                  roles: { researcher: { providerID: "test", modelID: "session-researcher" } },
                },
              },
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def.execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "researcher",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("session-researcher" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance(
    "role-split: session global wins when no session role (beats default role)",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 2,
              default: {
                global: { providerID: "test", modelID: "default-global" },
                roles: { researcher: { providerID: "test", modelID: "default-researcher" } },
              },
              sessions: {
                [chat.id]: { global: { providerID: "test", modelID: "session-global" } },
              },
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def.execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "researcher",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("session-global" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance(
    "role-split: default role wins when no session pins",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 2,
              default: {
                global: { providerID: "test", modelID: "default-global" },
                roles: { researcher: { providerID: "test", modelID: "default-researcher" } },
              },
              sessions: { ses_other: { providerID: "test", modelID: "other-m" } },
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def.execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "researcher",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("default-researcher" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance(
    "role-split: default global fallback when no role pins",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 2,
              default: { global: { providerID: "test", modelID: "default-global" } },
              sessions: {},
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def.execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "researcher",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("default-global" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance("role-split: unknown role falls back to global", () =>
    Effect.gen(function* () {
      const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
      const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
      const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
      const { chat, assistant } = yield* seed()
      const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
      const file = path.join(dir, "subagent-model.json")
      yield* Effect.promise(() =>
        fs.writeFile(
          file,
          JSON.stringify({
            version: 2,
            default: {
              global: { providerID: "test", modelID: "default-global" },
              roles: { researcher: { providerID: "test", modelID: "default-researcher" } },
            },
            sessions: {},
          }),
        ),
      ).pipe(Effect.orDie)
      const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      try {
        const tool = yield* TaskTool
        const def = yield* tool.init()
        let seen: SessionPrompt.PromptInput | undefined
        const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
        yield* def.execute(
          {
            description: "inspect bug",
            prompt: "look into the cache key path",
            subagent_type: "general",
          },
          {
            sessionID: chat.id,
            messageID: assistant.id,
            agent: "build",
            abort: new AbortController().signal,
            extra: { promptOps },
            messages: [],
            metadata: () => Effect.void,
            ask: () => Effect.void,
          },
        )
        expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
        expect(seen?.model?.modelID).toBe("default-global" as ModelV2.ID)
        expect(seen?.variant).toBeUndefined()
      } finally {
        if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
        yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(Effect.catch(() => Effect.void))
      }
    }),
  )

  it.instance(
    "role-split: legacy Pin default still works alongside RoleEntry session",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 1,
              default: { providerID: "test", modelID: "legacy-default" },
              sessions: {
                [chat.id]: {
                  global: { providerID: "test", modelID: "session-global" },
                  roles: { researcher: { providerID: "test", modelID: "session-researcher" } },
                },
              },
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def.execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "researcher",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("session-researcher" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance(
    "role-split: stale role pin falls through to global",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 2,
              default: {
                global: { providerID: "test", modelID: "default-global" },
                roles: { researcher: { providerID: "test", modelID: "default-researcher" } },
              },
              sessions: {
                [chat.id]: {
                  global: { providerID: "test", modelID: "session-global" },
                  roles: { researcher: { providerID: "test", modelID: "stale-m" } },
                },
              },
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        const providerStub = {
          getModel: (providerID: unknown, modelID: unknown) =>
            String(modelID) === "stale-m" ? Effect.fail(new Error("stale model")) : Effect.succeed({} as never),
        }
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def
            .execute(
              {
                description: "inspect bug",
                prompt: "look into the cache key path",
                subagent_type: "researcher",
              },
              {
                sessionID: chat.id,
                messageID: assistant.id,
                agent: "build",
                abort: new AbortController().signal,
                extra: { promptOps },
                messages: [],
                metadata: () => Effect.void,
                ask: () => Effect.void,
              },
            )
            .pipe(Effect.provideService(Provider.Service, providerStub as never))
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("session-global" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )

  it.instance(
    "role-split: explicit input.model still wins over roles",
    () =>
      Effect.gen(function* () {
        const fs = yield* Effect.promise(() => import("node:fs/promises")).pipe(Effect.orDie)
        const os = yield* Effect.promise(() => import("node:os")).pipe(Effect.orDie)
        const path = yield* Effect.promise(() => import("node:path")).pipe(Effect.orDie)
        const { chat, assistant } = yield* seed()
        const dir = yield* Effect.promise(() => fs.mkdtemp(path.join(os.tmpdir(), "submodel-"))).pipe(Effect.orDie)
        const file = path.join(dir, "subagent-model.json")
        yield* Effect.promise(() =>
          fs.writeFile(
            file,
            JSON.stringify({
              version: 2,
              default: {
                global: { providerID: "test", modelID: "default-global" },
                roles: { researcher: { providerID: "test", modelID: "default-researcher" } },
              },
              sessions: {
                [chat.id]: {
                  global: { providerID: "test", modelID: "session-global" },
                  roles: { researcher: { providerID: "test", modelID: "session-researcher" } },
                },
              },
            }),
          ),
        ).pipe(Effect.orDie)
        const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
        process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
        try {
          const tool = yield* TaskTool
          const def = yield* tool.init()
          let seen: SessionPrompt.PromptInput | undefined
          const promptOps = stubOps({ text: "role", onPrompt: (input) => (seen = input) })
          yield* def.execute(
            {
              description: "inspect bug",
              prompt: "look into the cache key path",
              subagent_type: "researcher",
              model: "test/input-m",
            },
            {
              sessionID: chat.id,
              messageID: assistant.id,
              agent: "build",
              abort: new AbortController().signal,
              extra: { promptOps },
              messages: [],
              metadata: () => Effect.void,
              ask: () => Effect.void,
            },
          )
          expect(seen?.model?.providerID).toBe("test" as ProviderV2.ID)
          expect(seen?.model?.modelID).toBe("input-m" as ModelV2.ID)
          expect(seen?.variant).toBeUndefined()
        } finally {
          if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
          else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
          yield* Effect.promise(() => fs.rm(dir, { recursive: true, force: true })).pipe(
            Effect.catch(() => Effect.void),
          )
        }
      }),
    {
      config: {
        agent: {
          researcher: {
            description: "Researcher",
            mode: "subagent",
          },
        },
      },
    },
  )
})

describe("task.subagent-model helpers", () => {
  test("parseSubagentModelInput: empty inherits, valid parses, malformed throws", () => {
    expect(parseSubagentModelInput(undefined)).toBeUndefined()
    expect(parseSubagentModelInput("   ")).toBeUndefined()
    expect(parseSubagentModelInput("test/pinned-model")).toEqual({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make("pinned-model"),
    })
    expect(parseSubagentModelInput("openrouter/openai/gpt-5")).toEqual({
      providerID: ProviderV2.ID.make("openrouter"),
      modelID: ModelV2.ID.make("openai/gpt-5"),
    })
    expect(() => parseSubagentModelInput("nope")).toThrow("provider/model")
    expect(() => parseSubagentModelInput("/only-model")).toThrow("provider/model")
    expect(() => parseSubagentModelInput("prov/")).toThrow("provider/model")
  })

  test("parseSubagentOverrideJson: nested + flat + trimmed, never throws", () => {
    expect(parseSubagentOverrideJson({ model: { providerID: "test", modelID: "m" } })).toEqual({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make("m"),
    })
    expect(parseSubagentOverrideJson({ providerID: "test", modelID: "m" })).toEqual({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make("m"),
    })
    expect(parseSubagentOverrideJson({ model: { providerID: "  test ", modelID: " m " } })).toEqual({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make("m"),
    })
    expect(parseSubagentOverrideJson(undefined)).toBeUndefined()
    expect(parseSubagentOverrideJson(null)).toBeUndefined()
    expect(parseSubagentOverrideJson({ model: { providerID: " ", modelID: "m" } })).toBeUndefined()
    expect(parseSubagentOverrideJson({ bogus: 1 })).toBeUndefined()
  })

  test("readSubagentOverride never throws and handles missing/bad content", async () => {
    const run = <A>(eff: Effect.Effect<A, any, any>) => Effect.runPromise(eff as Effect.Effect<A, never, never>)
    const stub = (text: string | undefined) =>
      ({
        readFileStringSafe: (_: string) => Effect.succeed(text),
      }) as Pick<FSUtil.Interface, "readFileStringSafe">
    expect(await run(readSubagentOverride(stub(JSON.stringify({ model: { providerID: "t", modelID: "m" } }))))).toEqual(
      { providerID: ProviderV2.ID.make("t"), modelID: ModelV2.ID.make("m") },
    )
    expect(await run(readSubagentOverride(stub(JSON.stringify({ providerID: "t", modelID: "m" }))))).toEqual({
      providerID: ProviderV2.ID.make("t"),
      modelID: ModelV2.ID.make("m"),
    })
    expect(await run(readSubagentOverride(stub(undefined)))).toBeUndefined()
    expect(await run(readSubagentOverride(stub("not-json{")))).toBeUndefined()
    expect(await run(readSubagentOverride(stub(JSON.stringify({ model: {} }))))).toBeUndefined()
  })

  test("parseSubagentSessionFile: session ?? default ?? legacy, never throws", () => {
    const sid = "ses_abc123"
    const pin = (m: string) => ({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make(m),
    })
    // versioned with both session + default
    expect(
      parseSubagentSessionFile(
        {
          version: 1,
          default: { providerID: "test", modelID: "d" },
          sessions: { [sid]: { providerID: "test", modelID: "s" } },
        },
        sid,
      ),
    ).toEqual({ sessionPin: pin("s"), defaultPin: pin("d") })
    // no session entry -> sessionPin undefined, default kept
    expect(
      parseSubagentSessionFile(
        {
          version: 1,
          default: { providerID: "test", modelID: "d" },
          sessions: { ses_other: { providerID: "test", modelID: "o" } },
        },
        sid,
      ),
    ).toEqual({ sessionPin: undefined, defaultPin: pin("d") })
    // explicit null session = cleared -> falls back to default
    expect(
      parseSubagentSessionFile(
        { version: 1, default: { providerID: "test", modelID: "d" }, sessions: { [sid]: null } },
        sid,
      ),
    ).toEqual({ sessionPin: undefined, defaultPin: pin("d") })
    // legacy { model } acts as default
    expect(parseSubagentSessionFile({ model: { providerID: "test", modelID: "legacy" } }, sid)).toEqual({
      sessionPin: undefined,
      defaultPin: pin("legacy"),
    })
    // flat legacy acts as default
    expect(parseSubagentSessionFile({ providerID: "test", modelID: "flat" }, sid)).toEqual({
      sessionPin: undefined,
      defaultPin: pin("flat"),
    })
    // versioned default wins over legacy model
    expect(
      parseSubagentSessionFile(
        { version: 1, default: { providerID: "test", modelID: "d" }, model: { providerID: "test", modelID: "legacy" } },
        sid,
      ),
    ).toEqual({ sessionPin: undefined, defaultPin: pin("d") })
    // trimmed pins, invalid session ignored, garbage never throws
    expect(
      parseSubagentSessionFile(
        {
          version: 1,
          default: { providerID: "  test ", modelID: " d " },
          sessions: { [sid]: { providerID: " ", modelID: "x" } },
        },
        sid,
      ),
    ).toEqual({ sessionPin: undefined, defaultPin: pin("d") })
    expect(parseSubagentSessionFile(undefined, sid)).toEqual({ sessionPin: undefined, defaultPin: undefined })
    expect(parseSubagentSessionFile(null, sid)).toEqual({ sessionPin: undefined, defaultPin: undefined })
    expect(parseSubagentSessionFile("not-an-object", sid)).toEqual({ sessionPin: undefined, defaultPin: undefined })
    expect(parseSubagentSessionFile({ version: 1, sessions: "nope" }, sid)).toEqual({
      sessionPin: undefined,
      defaultPin: undefined,
    })
  })

  test("readSessionOverride never throws and resolves per-session pins", async () => {
    const run = <A>(eff: Effect.Effect<A, any, any>) => Effect.runPromise(eff as Effect.Effect<A, never, never>)
    const nodeFs = await import("node:fs/promises")
    const nodeOs = await import("node:os")
    const nodePath = await import("node:path")
    const dir = await nodeFs.mkdtemp(nodePath.join(nodeOs.tmpdir(), "submodel-"))
    const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
    try {
      // versioned file: session + default
      const file = nodePath.join(dir, "subagent-model.json")
      await nodeFs.writeFile(
        file,
        JSON.stringify({
          version: 1,
          default: { providerID: "t", modelID: "d" },
          sessions: { ses_a: { providerID: "t", modelID: "s" } },
        }),
      )
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      expect(await run(readSessionOverride("ses_a"))).toEqual({
        sessionPin: { providerID: ProviderV2.ID.make("t"), modelID: ModelV2.ID.make("s") },
        defaultPin: { providerID: ProviderV2.ID.make("t"), modelID: ModelV2.ID.make("d") },
      })
      expect(await run(readSessionOverride("ses_missing"))).toEqual({
        sessionPin: undefined,
        defaultPin: { providerID: ProviderV2.ID.make("t"), modelID: ModelV2.ID.make("d") },
      })
      // missing file -> both undefined, never throws
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = nodePath.join(dir, "no-such-file.json")
      expect(await run(readSessionOverride("ses_a"))).toEqual({ sessionPin: undefined, defaultPin: undefined })
      // bad json -> both undefined, never throws
      await nodeFs.writeFile(file, "not-json{")
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      expect(await run(readSessionOverride("ses_a"))).toEqual({ sessionPin: undefined, defaultPin: undefined })
    } finally {
      if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
      await nodeFs.rm(dir, { recursive: true, force: true }).catch(() => {})
    }
  })

  test("normalizeRoleEntry: Pin migrates to global, RoleEntry splits, never throws", () => {
    const pin = (m: string) => ({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make(m),
    })
    // v1 Pin -> {global}
    expect(normalizeRoleEntry({ providerID: "test", modelID: "m" })).toEqual({ global: pin("m"), roles: {} })
    // RoleEntry with global + roles
    expect(
      normalizeRoleEntry({
        global: { providerID: "test", modelID: "g" },
        roles: { researcher: { providerID: "test", modelID: "r" } },
      }),
    ).toEqual({ global: pin("g"), roles: { researcher: pin("r") } })
    // role keys trim+lowercase, invalid pins dropped, never throws
    expect(
      normalizeRoleEntry({
        roles: {
          " Researcher ": { providerID: "test", modelID: "r" },
          "": { providerID: "test", modelID: "x" },
          broken: { providerID: " ", modelID: "x" },
        },
      }),
    ).toEqual({ global: undefined, roles: { researcher: pin("r") } })
    // long keys truncated to 32 chars (both sides normalize the same way)
    const long = "a".repeat(40)
    const norm = normalizeRoleEntry({ roles: { [long]: { providerID: "test", modelID: "r" } } })
    expect(norm.roles["a".repeat(32)]).toEqual(pin("r"))
    expect(normalizeRoleEntry(null)).toEqual({ global: undefined, roles: {} })
    expect(normalizeRoleEntry(undefined)).toEqual({ global: undefined, roles: {} })
    expect(normalizeRoleEntry("nope")).toEqual({ global: undefined, roles: {} })
    expect(normalizeRoleName(" Researcher ")).toBe("researcher")
    expect(normalizeRoleName("")).toBeUndefined()
    expect(normalizeRoleName(undefined)).toBeUndefined()
  })

  test("getRolePin: case-insensitive, unknown/empty falls back to undefined", () => {
    const entry = {
      global: { providerID: "test", modelID: "g" },
      roles: { researcher: { providerID: "test", modelID: "r" } },
    }
    expect(getRolePin(entry, "researcher")).toEqual({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make("r"),
    })
    expect(getRolePin(entry, " Researcher ")).toEqual({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make("r"),
    })
    expect(getRolePin(entry, "general")).toBeUndefined()
    expect(getRolePin(entry, "")).toBeUndefined()
    expect(getRolePin(entry, undefined)).toBeUndefined()
    // legacy Pin entry has no roles
    expect(getRolePin({ providerID: "test", modelID: "m" }, "researcher")).toBeUndefined()
  })

  test("parseSubagentOverrideJson understands RoleEntry (role ?? global)", () => {
    const pin = (m: string) => ({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make(m),
    })
    const entry = {
      global: { providerID: "test", modelID: "g" },
      roles: { researcher: { providerID: "test", modelID: "r" } },
    }
    expect(parseSubagentOverrideJson(entry)).toEqual(pin("g"))
    expect(parseSubagentOverrideJson(entry, "researcher")).toEqual(pin("r"))
    expect(parseSubagentOverrideJson(entry, "general")).toEqual(pin("g"))
    expect(parseSubagentOverrideJson(entry, "")).toEqual(pin("g"))
    // legacy shapes unchanged
    expect(parseSubagentOverrideJson({ providerID: "test", modelID: "m" })).toEqual(pin("m"))
  })

  test("parseSubagentSessionFile with role: role pins separated, legacy migrates, never throws", () => {
    const sid = "ses_role123"
    const pin = (m: string) => ({
      providerID: ProviderV2.ID.make("test"),
      modelID: ModelV2.ID.make(m),
    })
    const raw = {
      version: 2,
      default: {
        global: { providerID: "test", modelID: "dg" },
        roles: { researcher: { providerID: "test", modelID: "dr" } },
      },
      sessions: {
        [sid]: {
          global: { providerID: "test", modelID: "sg" },
          roles: { researcher: { providerID: "test", modelID: "sr" } },
        },
      },
    }
    const parsed = parseSubagentSessionFile(raw, sid, "researcher")
    expect(parsed.sessionPin).toEqual(pin("sg"))
    expect(parsed.defaultPin).toEqual(pin("dg"))
    expect(parsed.sessionRolePin).toEqual(pin("sr"))
    expect(parsed.defaultRolePin).toEqual(pin("dr"))
    // unknown role: role pins undefined, globals kept
    const unknown = parseSubagentSessionFile(raw, sid, "general")
    expect(unknown.sessionPin).toEqual(pin("sg"))
    expect(unknown.defaultPin).toEqual(pin("dg"))
    expect(unknown.sessionRolePin).toBeUndefined()
    expect(unknown.defaultRolePin).toBeUndefined()
    // no role: exactly 2 keys (backward compatible)
    expect(parseSubagentSessionFile(raw, sid)).toEqual({ sessionPin: pin("sg"), defaultPin: pin("dg") })
    // legacy Pin session migrates to global; legacy model acts as default.global
    const legacy = parseSubagentSessionFile(
      {
        version: 1,
        model: { providerID: "test", modelID: "lm" },
        sessions: { [sid]: { providerID: "test", modelID: "s" } },
      },
      sid,
      "researcher",
    )
    expect(legacy.sessionPin).toEqual(pin("s"))
    expect(legacy.defaultPin).toEqual(pin("lm"))
    expect(legacy.sessionRolePin).toBeUndefined()
    // explicit null session stays inherit
    const nulled = parseSubagentSessionFile(
      { version: 2, default: { global: { providerID: "test", modelID: "dg" } }, sessions: { [sid]: null } },
      sid,
      "researcher",
    )
    expect(nulled.sessionPin).toBeUndefined()
    expect(nulled.sessionRolePin).toBeUndefined()
    expect(nulled.defaultPin).toEqual(pin("dg"))
  })

  test("readSessionOverride with role resolves role pins from file", async () => {
    const run = <A>(eff: Effect.Effect<A, any, any>) => Effect.runPromise(eff as Effect.Effect<A, never, never>)
    const nodeFs = await import("node:fs/promises")
    const nodeOs = await import("node:os")
    const nodePath = await import("node:path")
    const dir = await nodeFs.mkdtemp(nodePath.join(nodeOs.tmpdir(), "submodel-"))
    const prev = process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
    try {
      const file = nodePath.join(dir, "subagent-model.json")
      await nodeFs.writeFile(
        file,
        JSON.stringify({
          version: 2,
          default: {
            global: { providerID: "t", modelID: "dg" },
            roles: { researcher: { providerID: "t", modelID: "dr" } },
          },
          sessions: {
            ses_a: {
              global: { providerID: "t", modelID: "sg" },
              roles: { researcher: { providerID: "t", modelID: "sr" } },
            },
          },
        }),
      )
      process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = file
      const withRole = await run(readSessionOverride("ses_a", "researcher"))
      expect(withRole.sessionPin).toEqual({
        providerID: ProviderV2.ID.make("t"),
        modelID: ModelV2.ID.make("sg"),
      })
      expect(withRole.sessionRolePin).toEqual({
        providerID: ProviderV2.ID.make("t"),
        modelID: ModelV2.ID.make("sr"),
      })
      expect(withRole.defaultRolePin).toEqual({
        providerID: ProviderV2.ID.make("t"),
        modelID: ModelV2.ID.make("dr"),
      })
      const unknown = await run(readSessionOverride("ses_a", "general"))
      expect(unknown.sessionRolePin).toBeUndefined()
      expect(unknown.sessionPin).toEqual({
        providerID: ProviderV2.ID.make("t"),
        modelID: ModelV2.ID.make("sg"),
      })
      // no role: backward-compatible 2-key shape
      expect(await run(readSessionOverride("ses_a"))).toEqual({
        sessionPin: { providerID: ProviderV2.ID.make("t"), modelID: ModelV2.ID.make("sg") },
        defaultPin: { providerID: ProviderV2.ID.make("t"), modelID: ModelV2.ID.make("dg") },
      })
    } finally {
      if (prev === undefined) delete process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"]
      else process.env["AETHYROS_ENGINE_SUBAGENT_MODEL_FILE"] = prev
      await nodeFs.rm(dir, { recursive: true, force: true }).catch(() => {})
    }
  })
})

const advisorReport = (verdict = "PROCEED_WITH_CHANGES", critique = false) =>
  [
    `CONSULTANT_VERDICT: ${verdict}`,
    "CONFIDENCE: high",
    "1. Goal and hidden requirements: [verified] preserve the interface.",
    "2. Research verification: symbol -> VERIFIED -> src/cache.ts:12.",
    "3. Recommended approach: update src/cache.ts; avoid a new framework.",
    "4. Findings:",
    "F1 high: [verified] cache key omits scope; src/cache.ts:12; include scope.",
    "5. Pre-mortem: stale keys; check two scopes.",
    "6. Work breakdown for implementers: src/cache.ts owned by one worker; parallel-safe no.",
    "7. Acceptance criteria for the reviewer: two scopes stay isolated; run cache checks.",
    "8. Open questions: none.",
    ...(critique ? ["9. Divergence from draft plan: use the scoped key."] : []),
  ].join("\n")

const consultantAgents = {
  researcher: { mode: "subagent" as const, description: "Researcher" },
  implementer: { mode: "subagent" as const, description: "Implementer" },
}

const consultantHarness = Effect.fnUntraced(function* () {
  const sessions = yield* Session.Service
  const seeded = yield* seed()
  const task = yield* TaskTool
  const def = yield* task.init()
  const disposition = yield* ConsultantDispositionTool
  const reconciliation = yield* disposition.init()
  yield* sessions.updatePart({
    id: PartID.ascending(),
    messageID: seeded.assistant.parentID,
    sessionID: seeded.chat.id,
    type: "text",
    text: "Fix scope cache exactly as requested.",
  })
  const context = {
    sessionID: seeded.chat.id,
    messageID: seeded.assistant.id,
    agent: "build",
    abort: new AbortController().signal,
    messages: [],
    metadata: () => Effect.void,
    ask: () => Effect.void,
  }
  const record = Effect.fnUntraced(function* (
    tool: string,
    input: Record<string, unknown>,
    result: { title: string; metadata: Record<string, unknown>; output: string },
  ) {
    yield* sessions.updatePart({
      id: PartID.ascending(),
      sessionID: seeded.chat.id,
      messageID: seeded.assistant.id,
      type: "tool",
      tool,
      callID: PartID.ascending(),
      state: { status: "completed", input, ...result, time: { start: Date.now(), end: Date.now() } },
    })
  })
  const launch = Effect.fnUntraced(function* (
    type: string,
    text = "Research: src/cache.ts:12 owns the key.",
    extra: Partial<Schema.Schema.Type<typeof Parameters>> = {},
    ops?: TaskPromptOps,
  ) {
    const input = {
      description: "Consultant pipeline test",
      prompt: "PRIVATE DRAFT MUST NEVER REACH FIRST CONSULTANT",
      subagent_type: type,
      ...(type === "consultant"
        ? {
            consultant_context: {
              constraints: "AGENTS.md: preserve scope, no unrelated changes.",
              paths: ["src/cache.ts"],
            },
          }
        : {}),
      ...extra,
    }
    const result = yield* def.execute(input, { ...context, extra: { promptOps: ops ?? stubOps({ text }) } })
    yield* record("task", input, result)
    return result
  })
  const reconcile = Effect.fnUntraced(function* (
    resultID: string,
    rows: ConsultantGate.Disposition[] = [{ id: "F1", action: "ACCEPT", reason: "Scope is required." }],
  ) {
    const input = { consultant_result_id: resultID, dispositions: rows }
    const result = yield* reconciliation.execute(input, context)
    yield* record("consultant_disposition", input, result)
    return result
  })
  return { ...seeded, context, sessions, launch, reconcile, record }
})

it.instance(
  "consultant gate requires completed research and consultation, independent of dispositions, and resets per request",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      expect(Exit.isFailure(yield* h.launch("implementer").pipe(Effect.exit))).toBe(true)
      expect(Exit.isFailure(yield* h.launch("consultant", advisorReport()).pipe(Effect.exit))).toBe(true)
      yield* h.launch("researcher")
      let brief = ""
      const report = yield* h.launch(
        "consultant",
        advisorReport(),
        { model: "test/test-model" },
        stubOps({
          text: advisorReport(),
          onPrompt: (input) => {
            brief = input.parts.flatMap((part) => (part.type === "text" ? [part.text] : [])).join("\n")
          },
        }),
      )
      expect(brief).toContain("Fix scope cache exactly as requested.")
      expect(brief).toContain("src/cache.ts:12")
      expect(brief).toContain("AGENTS.md")
      expect(brief).not.toContain("PRIVATE DRAFT")
      expect(report.output.startsWith(ConsultantGate.SAME_MODEL_WARNING)).toBe(true)
      expect(report.metadata.consultantVerdict).toBe("PROCEED_WITH_CHANGES")
      yield* h.launch("implementer", "Completed consultation unlocks implementation without dispositions.")
      const reconciled = yield* h.reconcile(report.metadata.consultantResultId!, [
        { id: "F1", finding: "Use the scoped cache key", action: "ACCEPT", reason: "Scope is required." },
      ])
      expect(reconciled.metadata.consultantGate.dispositions?.[0].finding).toBe("Use the scoped cache key")
      const result = yield* h.launch("implementer", "Scoped key implemented.")
      expect(result.output).toContain("Scoped key implemented.")
      yield* h.sessions.updateMessage({
        id: MessageID.ascending(),
        role: "user",
        sessionID: h.chat.id,
        agent: "build",
        model: ref,
        time: { created: Date.now() },
      })
      expect(Exit.isFailure(yield* h.launch("implementer").pipe(Effect.exit))).toBe(true)
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "consultant verdicts are advisory and normal completion unlocks implementers",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      yield* h.launch("researcher")
      const blocked = yield* h.launch("consultant", advisorReport("BLOCK"))
      expect(blocked.metadata.consultantVerdict).toBe("BLOCK")
      yield* h.launch("implementer")
      yield* h.launch("consultant", advisorReport("BLOCK"))
      const last = yield* h.launch("consultant", advisorReport("BLOCK"))
      expect(last.output).toContain("Escalate to the user")
      yield* h.launch("implementer")
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "consultant accepts unstructured and over-limit output once, and allows one critique",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      yield* h.launch("researcher")
      let calls = 0
      const prose = "Check the cache key in src/cache.ts:12. " + "Advice ".repeat(1600)
      const result = yield* h.launch(
        "consultant",
        "",
        { model: "test/other-model" },
        {
          ...stubOps(),
          prompt: (input) =>
            Effect.sync(() => {
              calls++
              return reply(input, prose)
            }),
        },
      )
      expect(calls).toBe(1)
      expect(result.metadata.consultantSameModel).toBeUndefined()
      expect(result.metadata.consultantVerdict).toBeUndefined()
      expect(result.output).toContain(prose)
      yield* h.launch("implementer")
      // No format, finding-ID, citation, or verdict checks on the optional audit table.
      yield* h.reconcile(result.metadata.consultantResultId!, [
        { id: "advice-1", action: "MODIFY", reason: "Keep only the scoped change." },
      ])
      yield* h.launch("consultant", "Plain critique, no numbered sections.", {
        consultant_mode: "critique",
        consultant_plan: "Draft scoped key",
        consultant_evidence: "src/cache.ts:12",
      })
      expect(
        Exit.isFailure(
          yield* h
            .launch("consultant", "Again", {
              consultant_mode: "critique",
              consultant_plan: "Again",
              consultant_evidence: "src/cache.ts:12",
            })
            .pipe(Effect.exit),
        ),
      ).toBe(true)
      expect(Exit.isFailure(yield* h.launch("consultant", "Advice", { background: true }).pipe(Effect.exit))).toBe(true)
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "user config may disable the gate and same-model warning",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      yield* h.launch("implementer")
      yield* h.launch("researcher")
      const result = yield* h.launch("consultant", advisorReport(), { model: "test/test-model" })
      expect(result.output).not.toContain(ConsultantGate.SAME_MODEL_WARNING)
    }),
  { config: { agent: consultantAgents, consultant: { required: false, allow_same_model: true } } },
)

it.instance(
  "consultant role override wins over All and inherited parent",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const file = `/tmp/consultant-role-${h.chat.id}.json`
      yield* Effect.promise(() =>
        Bun.write(
          file,
          JSON.stringify({
            version: 2,
            sessions: {
              [h.chat.id]: {
                global: { providerID: "test", modelID: "test-model" },
                roles: { consultant: { providerID: "test", modelID: "independent" } },
              },
            },
          }),
        ),
      )
      const previous = process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE
      process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE = file
      try {
        yield* h.launch("researcher")
        const report = yield* h.launch("consultant", advisorReport())
        expect(report.metadata.model.modelID).toBe("independent")
        expect(report.metadata.consultantSameModel).toBeUndefined()
      } finally {
        if (previous === undefined) delete process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE
        else process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE = previous
        yield* Effect.promise(() => Bun.file(file).delete())
      }
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "consultant permits implementation after BLOCK recovery and guards failed newer reports",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      yield* h.launch("researcher")
      yield* h.launch("consultant", advisorReport("BLOCK"))
      yield* h.launch("researcher", "Verified correction src/cache.ts:12")
      const result = yield* h.launch("consultant", advisorReport("PROCEED"))
      yield* h.reconcile(result.metadata.consultantResultId!)
      yield* h.launch("implementer")
      yield* h.sessions.updatePart({
        id: PartID.ascending(),
        messageID: h.assistant.id,
        sessionID: h.chat.id,
        type: "tool",
        tool: "task",
        callID: "failed-consultant",
        state: {
          status: "error",
          input: { subagent_type: "consultant" },
          error: "Malformed report",
          time: { start: Date.now(), end: Date.now() },
        },
      })
      const denied = yield* h.launch("implementer").pipe(Effect.exit)
      expect(Exit.isFailure(denied)).toBe(true)
      if (Exit.isFailure(denied)) expect(Cause.pretty(denied.cause)).toContain("latest consultant failed")
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "trivial requests do not require the gate, and synthetic background messages do not reset it",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const trivial = yield* ConsultantGate.load(h.chat.id)
      expect(trivial.events).toHaveLength(0)
      yield* h.launch("general", "Quick answer")
      yield* h.launch("researcher")
      const result = yield* h.launch("consultant", advisorReport("PROCEED"))
      yield* h.reconcile(result.metadata.consultantResultId!)
      const injected = yield* h.sessions.updateMessage({
        id: MessageID.ascending(),
        role: "user",
        sessionID: h.chat.id,
        agent: "build",
        model: ref,
        time: { created: Date.now() },
      })
      yield* h.sessions.updatePart({
        id: PartID.ascending(),
        messageID: injected.id,
        sessionID: h.chat.id,
        type: "text",
        synthetic: true,
        text: "Background task completed",
      })
      yield* h.launch("implementer")
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "consultant depth is fixed at one even when other subagents may nest",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const child = yield* h.sessions.create({ parentID: h.chat.id, title: "Nested caller" })
      const task = yield* TaskTool
      const def = yield* task.init()
      const exit = yield* def
        .execute(
          { description: "nested consultant", prompt: "inspect", subagent_type: "consultant" },
          { ...h.context, sessionID: child.id, extra: { promptOps: stubOps() } },
        )
        .pipe(Effect.exit)
      expect(Exit.isFailure(exit)).toBe(true)
      if (Exit.isFailure(exit)) expect(Cause.pretty(exit.cause)).toContain("depth 1 only")
    }),
  { config: { agent: consultantAgents, subagent_depth: 3 } },
)

test("consultant metadata extraction is optional and never verifies report formatting", () => {
  expect(ConsultantGate.report(advisorReport()).findings).toEqual([{ id: "F1", severity: "high" }])
  const prose = "Ordinary prose with no headings or verdict. " + "Advice ".repeat(2000)
  expect(ConsultantGate.report(prose)).toEqual({ report: prose, findings: [], verdict: undefined })
  expect(ConsultantGate.report("**CONSULTANT_VERDICT:** proceed_with_changes").verdict).toBe("PROCEED_WITH_CHANGES")
  expect(ConsultantGate.report("F1 high: first\nF1 high: repeated").findings).toHaveLength(1)
})

it.instance(
  "consultant request scope recognizes command subtask requests and pending sibling consultants",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const state = yield* ConsultantGate.load(h.chat.id)
      const request: SessionV1.WithParts = {
        ...state.request,
        parts: [
          {
            id: PartID.ascending(),
            sessionID: h.chat.id,
            messageID: h.assistant.parentID,
            type: "subtask",
            agent: "researcher",
            prompt: "Verbatim command brief",
            description: "Read the cache",
          },
        ],
      }
      expect(ConsultantGate.stateFromMessages([request]).request.info.id).toBe(h.assistant.parentID)
      expect(ConsultantGate.originalRequest(request)).toBe("Verbatim command brief")
      const pending: SessionV1.ToolPart = {
        id: PartID.ascending(),
        sessionID: h.chat.id,
        messageID: h.assistant.id,
        type: "tool",
        tool: "task",
        callID: "sibling-consultant",
        state: { status: "pending", input: { subagent_type: "consultant" }, raw: "" },
      }
      const blocked = ConsultantGate.stateFromMessages(
        [request, { info: h.assistant, parts: [pending] }],
        "implementer-call",
      )
      expect(blocked.pendingConsultant).toBe(true)
      expect(() => ConsultantGate.assertImplementation(blocked, ConsultantGate.policy())).toThrow(
        "foreground consultant",
      )
    }),
  { config: { agent: consultantAgents } },
)

it.instance(
  "desktop concurrent role saves reach the actual consultant child model",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const file = `/tmp/consultant-desktop-bridge-${h.chat.id}.json`
      const previous = process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE
      process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE = file
      try {
        yield* Effect.promise(() =>
          Promise.all([
            saveSubagentModelFile(file, { providerID: "test", modelID: "independent" }, undefined, "consultant"),
            saveSubagentModelFile(file, { providerID: "test", modelID: "test-model" }),
            saveSubagentModelFile(file, { providerID: "test", modelID: "research-model" }, undefined, "researcher"),
          ]),
        )
        yield* h.launch("researcher")
        let childModel: unknown
        const result = yield* h.launch(
          "consultant",
          "Plain independent advice.",
          {},
          stubOps({
            text: "Plain independent advice.",
            onPrompt: (input) => {
              childModel = input.model
            },
          }),
        )
        expect(childModel).toEqual({ providerID: "test", modelID: "independent" })
        expect(result.metadata.model).toEqual(childModel)
        expect(result.metadata.consultantSameModel).toBeUndefined()
        yield* h.launch("implementer")
      } finally {
        if (previous === undefined) delete process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE
        else process.env.AETHYROS_ENGINE_SUBAGENT_MODEL_FILE = previous
        yield* Effect.promise(() => Bun.file(file).delete())
      }
    }),
  { config: { agent: consultantAgents } },
)

background.instance("background completion replaces the launch output on the original task card", () =>
  Effect.gen(function* () {
    const sessions = yield* Session.Service
    const { chat, assistant } = yield* seed()
    const child = defer<string>()
    const notified = defer<boolean>()
    const tool = yield* (yield* TaskTool).init()
    const id = PartID.ascending()
    const callID = "background-card-proof"
    const params = {
      description: "public arithmetic",
      prompt: "arithmetic only",
      subagent_type: "general",
      background: true,
    }
    const result = yield* tool.execute(params, {
      sessionID: chat.id,
      messageID: assistant.id,
      agent: "build",
      callID,
      abort: new AbortController().signal,
      messages: [],
      metadata: () => Effect.void,
      ask: () => Effect.void,
      extra: {
        promptOps: {
          ...stubOps(),
          prompt: (input) =>
            input.sessionID === chat.id
              ? Effect.sync(() => {
                  notified.resolve(true)
                  return reply(input, "acknowledged")
                })
              : Effect.promise(() => child.promise).pipe(Effect.map((text) => reply(input, text))),
        } satisfies TaskPromptOps,
      },
    })
    yield* sessions.updatePart({
      id,
      sessionID: chat.id,
      messageID: assistant.id,
      type: "tool",
      tool: "task",
      callID,
      state: {
        status: "completed",
        input: params,
        title: result.title,
        output: result.output,
        metadata: result.metadata,
        time: { start: 1, end: 2 },
      },
    })
    child.resolve("## Findings\n- 6 times 7 is 42")
    yield* Effect.promise(() => notified.promise)
    const part = yield* sessions.getPart({ sessionID: chat.id, messageID: assistant.id, partID: id })
    expect(part?.id).toBe(id)
    expect(part?.type).toBe("tool")
    if (part?.type !== "tool" || part.state.status !== "completed")
      throw new Error("Missing original completed task card")
    expect(part.state.output).toContain("6 times 7 is 42")
    expect(part.state.output).not.toContain("Background task started")
    expect(part.state.metadata.background).toBe(false)
  }),
)

const v2Advisory = InstallationChannel === "v2" ? it.instance : it.instance.skip

v2Advisory(
  "v2 advisory returns to the main agent without spawning, then accepts a reasoned proceed",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const advice = yield* h.launch("implementer")
      expect(advice.metadata.implementationDecisionRequired).toBe(true)
      expect(advice.output).toContain("no Implementer has been spawned")
      expect(advice.output).toContain("Do not automatically respawn both")
      expect(yield* h.sessions.children(h.chat.id)).toHaveLength(0)
      const incomplete = yield* h.launch("implementer", "done", {
        implementation_decision: "proceed",
        implementation_reason: "  ",
      })
      expect(incomplete.metadata.implementationDecisionRequired).toBe(true)
      expect(yield* h.sessions.children(h.chat.id)).toHaveLength(0)
      let brief = ""
      const reason = "Existing verified src/cache.ts:12 evidence is enough for this bounded correction."
      const result = yield* h.launch(
        "implementer",
        "done",
        { implementation_decision: "proceed", implementation_reason: reason },
        stubOps({
          onPrompt: (input) => {
            brief = input.parts.flatMap((p) => (p.type === "text" ? [p.text] : [])).join("\n")
          },
        }),
      )
      expect(result.metadata.implementationDecisionRequired).toBeUndefined()
      expect(result.metadata.implementationReason).toBe(reason)
      expect(brief).toContain(reason)
      expect(brief).toContain("Report any new material uncertainty")
      expect(yield* h.sessions.children(h.chat.id)).toHaveLength(1)
      const implementer = yield* (yield* Agent.Service).get("implementer")
      expect(implementer?.prompt).toContain("main agent owns workflow decisions")
    }),
  { config: { agent: consultantAgents } },
)

v2Advisory(
  "v2 advisory reuses research for consultation and lets the main agent resolve BLOCK",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      let brief = ""
      const report = yield* h.launch(
        "consultant",
        advisorReport("BLOCK"),
        {
          consultant_research: "Existing research: src/cache.ts:12 omits scope; the user clarified the required scope.",
        },
        stubOps({
          text: advisorReport("BLOCK"),
          onPrompt: (input) => {
            brief = input.parts.flatMap((p) => (p.type === "text" ? [p.text] : [])).join("\n")
          },
        }),
      )
      expect(brief).toContain("REUSED RESEARCH / EXISTING EVIDENCE")
      expect(brief).not.toContain("PRIVATE DRAFT MUST NEVER REACH FIRST CONSULTANT")
      expect(report.metadata.consultantGate.reusedResearch).toBe(true)
      expect(report.output).not.toContain("repeat research/consultation as instructed")
      const state = yield* ConsultantGate.load(h.chat.id)
      expect(state.research).toHaveLength(0)
      const advice = yield* h.launch("implementer")
      expect(advice.metadata.implementationDecisionRequired).toBe(true)
      expect(advice.output).toContain("blocking concerns")
      yield* h.launch("implementer", "done", {
        implementation_decision: "proceed",
        implementation_reason:
          "The cited blocker is resolved by the existing scope evidence; implement only the scoped key and verify it.",
      })
      const children = yield* h.sessions.children(h.chat.id)
      expect(children).toHaveLength(2)
      expect(children.some((c) => c.title.includes("researcher"))).toBe(false)
    }),
  { config: { agent: consultantAgents } },
)

v2Advisory(
  "v2 advisory reports pending, failed and changed context without forcing a rerun",
  () =>
    Effect.gen(function* () {
      const h = yield* consultantHarness()
      const state = yield* ConsultantGate.load(h.chat.id)
      const policy = ConsultantGate.policy()
      const changed = {
        ...state,
        pendingConsultant: true,
        failedConsultant: true,
        research: [
          {
            event: { requestID: state.request.info.id, id: "new", phase: "research" as const, policy },
            output: "Updated evidence",
          },
        ],
        events: [
          {
            requestID: state.request.info.id,
            id: "old",
            phase: "consultant" as const,
            policy,
            researchID: "old-research",
            resultID: "report",
            report: "Earlier verified advice",
          },
        ],
      }
      expect(ConsultantGate.implementationAdvice(changed, policy).decisionRequired).toBe(true)
      expect(ConsultantGate.implementationAdvice(changed, policy).concerns).toHaveLength(3)
      expect(
        ConsultantGate.implementationAdvice(
          changed,
          policy,
          "proceed",
          "Changed evidence does not affect the assigned file; the existing report covers this scope.",
        ).decisionRequired,
      ).toBe(false)
      expect(ConsultantGate.implementationAdvice(state, { ...policy, required: false }).decisionRequired).toBe(false)
    }),
  { config: { agent: consultantAgents } },
)
