# Aethyros Engine

The engine Aethyros runs every model session in: providers and models, agents and their prompts, tools (files, shell,
web, LSP), permissions, MCP servers, questions, the to-do list, snapshots, and compaction. It serves an HTTP API on a
loopback port with a password that is new at each start.

```bash
bun script/build-node.ts      # → dist/node/node.js, bundled into the apps by packages/desktop
bun test                      # the engine's own tests
```

Aethyros configures it through `AETHYROS_ENGINE_CONFIG_CONTENT` (its agents, Aethyros's MCP server, and the providers
you added) and gives it its own profile under `~/.aethyros/engine`.
