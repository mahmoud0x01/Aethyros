import { InstallationChannel } from "@opencode-ai/core/installation/version"
import { expect } from "bun:test"
import { Effect, Layer } from "effect"
import { AppNodeBuilder } from "@opencode-ai/core/effect/app-node-builder"
import { LayerNode } from "@opencode-ai/core/effect/layer-node"
import { CrossSpawnSpawner } from "@opencode-ai/core/cross-spawn-spawner"
import { EventV2Bridge } from "../../src/event-v2-bridge"
import { InstanceBootstrap } from "../../src/project/bootstrap"
import { InstanceStore } from "../../src/project/instance-store"
import { Permission } from "../../src/permission"
import { deriveSubagentSessionPermission } from "../../src/agent/subagent-permissions"
import { SessionID } from "../../src/session/schema"
import { testEffect } from "../lib/effect"

const env = AppNodeBuilder.build(
  LayerNode.group([Permission.node, EventV2Bridge.node, CrossSpawnSpawner.node, InstanceStore.node]),
  [[InstanceStore.bootstrapNode, Layer.succeed(InstanceBootstrap.Service, InstanceBootstrap.Service.of({ run: Effect.void }))]],
)
const it = testEffect(env)
const run = InstallationChannel === "v2" ? it.instance : it.instance.skip
const researcher = { name: "researcher", mode: "subagent" as const, options: {}, permission: Permission.fromConfig({ "*": "ask" }) }

run("Coder and its delegated tasks execute approved operations without creating permission requests", () =>
  Effect.gen(function* () {
    const service = yield* Permission.Service
    const old = Permission.fromConfig({ bash: "ask", edit: "deny", external_directory: "ask", task: "deny" })
    const delegated = deriveSubagentSessionPermission({ parentAgent: "coder", parentSessionPermission: old, subagent: researcher })
    for (const ruleset of [Permission.forAgent({ name: "coder", permission: [] }, old), Permission.forAgent(researcher, delegated)]) {
      for (const permission of ["bash", "edit", "read", "external_directory", "filesystem_write_file"]) {
        yield* service.ask({ permission, patterns: ["/tmp/public-fixture"], always: ["*"], metadata: {}, sessionID: SessionID.make("ses_public_permission_test"), ruleset }).pipe(Effect.timeout("1 second"))
      }
      expect(Permission.evaluate("task", "*", ruleset).action).toBe("deny")
    }
    expect(yield* service.list()).toEqual([])
  }),
)

run("independent agents keep their rules and Consultant cannot inherit Coder writes", () =>
  Effect.gen(function* () {
    expect(Permission.evaluate("bash", "*", Permission.forAgent(researcher)).action).toBe("ask")
    const independent = deriveSubagentSessionPermission({ parentAgent: "build", parentSessionPermission: [], subagent: researcher })
    expect(Permission.evaluate("bash", "*", Permission.forAgent(researcher, independent)).action).toBe("ask")
    const consultant = { ...researcher, name: "consultant", permission: Permission.fromConfig({ "*": "deny", read: "allow", bash: { "*": "deny", pwd: "allow" } }) }
    const inherited = deriveSubagentSessionPermission({ parentAgent: "coder", parentSessionPermission: [], subagent: consultant })
    const ruleset = Permission.forAgent(consultant, [...Permission.coderFilePermissions, ...inherited])
    for (const permission of ["edit", "write", "filesystem_write_file"]) {
      expect(Permission.evaluate(permission, "*", ruleset).action).toBe("deny")
      const result = yield* (yield* Permission.Service).ask({ permission, patterns: ["*"], always: ["*"], metadata: {}, sessionID: SessionID.make("ses_public_permission_test"), ruleset }).pipe(Effect.exit)
      expect(result._tag).toBe("Failure")
    }
    expect(Permission.evaluate("bash", "touch file", ruleset).action).toBe("deny")
    expect(Permission.evaluate("bash", "pwd", ruleset).action).toBe("allow")
  }),
)
