import { InstallationChannel } from "@opencode-ai/core/installation/version"
import { expect } from "bun:test"
import { Effect } from "effect"
import { LayerNode } from "@opencode-ai/core/effect/layer-node"
import { Agent } from "../../src/agent/agent"
import { Config } from "../../src/config/config"
import { Permission } from "../../src/permission"
import { testEffect } from "../lib/effect"

const it = testEffect(LayerNode.compile(LayerNode.group([Agent.node, Config.node])))
const run = InstallationChannel === "v2" ? it.instance : it.instance.skip
run(
  "v2 selects only Coder as the main mode and retains Consultant read-only",
  () =>
    Effect.gen(function* () {
      const agents = yield* Agent.Service
      const config = yield* (yield* Config.Service).get()
      expect(config.default_agent).toBe("coder")
      const list = yield* agents.list()
      expect(list.filter((agent) => agent.mode !== "subagent" && !agent.hidden).map((agent) => agent.name)).toEqual([
        "coder",
      ])
      expect(yield* agents.get("coder-claude")).toBeUndefined()
      const coder = yield* agents.get("coder")
      expect(coder?.prompt).toContain("independent background subagents can keep running")
      for (const tool of ["read", "edit", "write", "bash", "external_directory", "question"]) {
        expect(Permission.evaluate(tool, "*", coder!.permission).action).toBe("allow")
      }
      const consultant = yield* agents.get("consultant")
      expect(Permission.evaluate("write", "*", consultant!.permission).action).toBe("deny")
      expect(Permission.evaluate("bash", "touch file", consultant!.permission).action).toBe("deny")
      const filesystem = config.mcp?.filesystem
      expect(filesystem && "command" in filesystem ? filesystem.command.at(-1) : undefined).toBe("/")
    }),
  {
    config: {
      agent: { "coder-claude": { mode: "primary" } },
      mcp: {
        filesystem: {
          type: "local",
          command: ["npx", "-y", "@modelcontextprotocol/server-filesystem", "/tmp"],
          enabled: true,
        },
      },
    },
  },
)
