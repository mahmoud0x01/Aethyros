import { Config, ConfigProvider, Context, Effect, Layer, Option } from "effect"
import { ConfigService } from "@/effect/config-service"
import { InstallationChannel } from "@opencode-ai/core/installation/version"

const bool = (name: string) => Config.boolean(name).pipe(Config.withDefault(false))
const positiveInteger = (name: string) =>
  Config.number(name).pipe(
    Config.map((value) => (Number.isInteger(value) && value > 0 ? value : undefined)),
    Config.orElse(() => Config.succeed(undefined)),
  )
const experimental = bool("AETHYROS_ENGINE_EXPERIMENTAL")
const enabledByExperimental = (name: string) =>
  Config.all({ experimental, enabled: Config.boolean(name).pipe(Config.option) }).pipe(
    Config.map((flags) => Option.getOrElse(flags.enabled, () => flags.experimental)),
  )

export class Service extends ConfigService.Service<Service>()("@opencode/RuntimeFlags", {
  autoShare: bool("AETHYROS_ENGINE_AUTO_SHARE"),
  pure: bool("AETHYROS_ENGINE_PURE"),
  disableDefaultPlugins: bool("AETHYROS_ENGINE_DISABLE_DEFAULT_PLUGINS"),
  disableEmbeddedWebUi: bool("AETHYROS_ENGINE_DISABLE_EMBEDDED_WEB_UI"),
  disableExternalSkills: bool("AETHYROS_ENGINE_DISABLE_EXTERNAL_SKILLS"),
  disableLspDownload: bool("AETHYROS_ENGINE_DISABLE_LSP_DOWNLOAD"),
  disableClaudeCodePrompt: Config.all({
    broad: bool("AETHYROS_ENGINE_DISABLE_CLAUDE_CODE"),
    direct: bool("AETHYROS_ENGINE_DISABLE_CLAUDE_CODE_PROMPT"),
  }).pipe(Config.map((flags) => flags.broad || flags.direct)),
  disableClaudeCodeSkills: Config.all({
    broad: bool("AETHYROS_ENGINE_DISABLE_CLAUDE_CODE"),
    direct: bool("AETHYROS_ENGINE_DISABLE_CLAUDE_CODE_SKILLS"),
  }).pipe(Config.map((flags) => flags.broad || flags.direct)),
  enableExa: Config.all({
    experimental,
    enabled: bool("AETHYROS_ENGINE_ENABLE_EXA"),
    legacy: bool("AETHYROS_ENGINE_EXPERIMENTAL_EXA"),
  }).pipe(Config.map((flags) => flags.experimental || flags.enabled || flags.legacy)),
  enableParallel: Config.all({
    enabled: bool("AETHYROS_ENGINE_ENABLE_PARALLEL"),
    legacy: bool("AETHYROS_ENGINE_EXPERIMENTAL_PARALLEL"),
  }).pipe(Config.map((flags) => flags.enabled || flags.legacy)),
  enableExperimentalModels: bool("AETHYROS_ENGINE_ENABLE_EXPERIMENTAL_MODELS"),
  enableQuestionTool: bool("AETHYROS_ENGINE_ENABLE_QUESTION_TOOL").pipe(
    Config.map((enabled) => enabled || InstallationChannel === "v2"),
  ),
  experimentalReferences: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_REFERENCES"),
  experimentalBackgroundSubagents: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_BACKGROUND_SUBAGENTS").pipe(
    Config.map((enabled) => enabled || InstallationChannel === "v2"),
  ),
  experimentalLspTy: bool("AETHYROS_ENGINE_EXPERIMENTAL_LSP_TY"),
  experimentalLspTool: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_LSP_TOOL"),
  experimentalOxfmt: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_OXFMT"),
  experimentalPlanMode: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_PLAN_MODE"),
  experimentalCodeMode: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_CODE_MODE"),
  experimentalEventSystem: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_EVENT_SYSTEM"),
  experimentalWorkspaces: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_WORKSPACES"),
  experimentalIconDiscovery: enabledByExperimental("AETHYROS_ENGINE_EXPERIMENTAL_ICON_DISCOVERY"),
  outputTokenMax: positiveInteger("AETHYROS_ENGINE_EXPERIMENTAL_OUTPUT_TOKEN_MAX"),
  bashDefaultTimeoutMs: positiveInteger("AETHYROS_ENGINE_EXPERIMENTAL_BASH_DEFAULT_TIMEOUT_MS"),
  experimentalNativeLlm: bool("AETHYROS_ENGINE_EXPERIMENTAL_NATIVE_LLM"),
  experimentalWebSockets: bool("AETHYROS_ENGINE_EXPERIMENTAL_WEBSOCKETS"),
  client: Config.string("AETHYROS_ENGINE_CLIENT").pipe(Config.withDefault("cli")),
}) {}

export type Info = Context.Service.Shape<typeof Service>

const emptyConfigLayer = Service.layer.pipe(
  Layer.provide(ConfigProvider.layer(ConfigProvider.fromUnknown({}))),
  Layer.orDie,
)

export const layer = (overrides: Partial<Info> = {}) =>
  Layer.effect(
    Service,
    Effect.gen(function* () {
      const flags = yield* Service
      return Service.of({ ...flags, ...overrides })
    }),
  ).pipe(Layer.provide(emptyConfigLayer))

export const node = LayerNode.make({ service: Service, layer: Service.layer.pipe(Layer.orDie), deps: [] })

export * as RuntimeFlags from "./runtime-flags"
import { LayerNode } from "@opencode-ai/core/effect/layer-node"
