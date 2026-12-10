import path from "path"

process.env.AETHYROS_ENGINE_DB = ":memory:"
process.env.NPM_CONFIG_AUDIT = "false"
process.env.AETHYROS_ENGINE_MODELS_PATH = path.join(import.meta.dir, "plugin", "fixtures", "models-dev.json")
process.env.AETHYROS_ENGINE_DISABLE_MODELS_FETCH = "true"
