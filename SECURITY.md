# Security

## Reporting a vulnerability

Please do not open a public issue for a security problem. Report it privately through
[GitHub's security advisories](https://github.com/mahmoud0x01/Aethyros/security/advisories/new) for this repository, with the steps to reproduce it and
what an attacker could do. We will acknowledge the report, keep you informed, and credit you when the fix is released
if you wish.

## Threat model

Aethyros runs AI agents on your own computer with access to real tools: the shell, your files, the web, and any MCP
servers you connect.

- **No sandbox.** The agents run with your user's permissions. In *Ask* mode, commands, file edits and browser actions
  wait for your approval on their card; in *Full access* they run without asking. Approval is a safeguard for your
  attention, not an isolation boundary. For isolation, run Aethyros in a virtual machine or a container.
- **Local services.** The engine, the service and (on Linux) the interface host listen on `127.0.0.1` only. The engine
  requires a password and the service a token, both generated at each start; the Linux interface holds a per-launch
  key in an HTTP-only, same-site cookie and refuses cross-origin requests.
- **Keys.** Provider API keys are kept in the engine's credential store under `~/.aethyros/engine`, never in Aethyros's
  own files, the trace or the logs.
- **Prompt injection.** Content the agents read (web pages, files, tool output) can try to steer them. Aethyros's brain
  reviews the worker's session, but it is a model too; keep *Ask* mode for work you do not fully trust.

### Out of scope

| Category | Why |
| --- | --- |
| Actions you approved, or ran in *Full access* | The agent did what it was permitted to do. |
| Escaping the permission prompts by design | The prompts are not a sandbox (see above). |
| Behavior of third-party models, providers or MCP servers | Report those to their maintainers. |
