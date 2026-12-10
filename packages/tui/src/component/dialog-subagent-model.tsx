import { createMemo, createSignal } from "solid-js"
import { normalizeSubagentRole, SUBAGENT_ROLES, type SubagentRoleScope } from "../context/local"
import { useLocal } from "../context/local"
import { map, pipe, flatMap, entries, filter, sortBy, take } from "remeda"
import { DialogSelect } from "../ui/dialog-select"
import { useDialog } from "../ui/dialog"
import { createDialogProviderOptions, DialogProvider } from "./dialog-provider"
import * as fuzzysort from "fuzzysort"
import { useConnected } from "./use-connected"
import { useSync } from "../context/sync"

export function DialogSubagentModel(props: { providerID?: string; initialRole?: string }) {
  const local = useLocal()
  const sync = useSync()
  const dialog = useDialog()
  const [query, setQuery] = createSignal("")
  const [role, setRole] = createSignal<SubagentRoleScope>(normalizeSubagentRole(props.initialRole) ?? "all")

  const connected = useConnected()
  const providers = createDialogProviderOptions()

  const showExtra = createMemo(() => connected() && !props.providerID)

  function roleScope(): string | undefined {
    const value = role()
    return value === "all" ? undefined : value
  }

  function describePin(pin: { providerID: string; modelID: string } | undefined): string {
    if (!pin) return "inherit"
    const provider = sync.data.provider.find((item) => item.id === pin.providerID)
    const info = provider?.models[pin.modelID]
    return info?.name ?? pin.modelID
  }

  const roleOptions = createMemo(() => {
    if (query().trim().length > 0) return []
    const scopes: SubagentRoleScope[] = ["all", ...SUBAGENT_ROLES]
    return scopes.map((scope) => {
      const selected = role() === scope
      const pin = scope === "all" ? local.subagentModel.current() : local.subagentModel.current(scope)
      return {
        // Sentinel string value: never deep-equals a Pin/`current`, so role rows
        // are never highlighted as the current model; the ●/○ prefix shows scope.
        key: `role:${scope}`,
        value: `role:${scope}`,
        title: `${selected ? "● " : "○ "}${scope === "all" ? "All (global)" : scope}`,
        description: describePin(pin),
        category: "Role",
        onSelect() {
          // Role pick only switches scope — the dialog stays open.
          setRole(scope)
        },
      }
    })
  })

  const options = createMemo(() => {
    const needle = query().trim()
    const showSections = showExtra() && needle.length === 0
    const favorites = connected() ? local.model.favorite() : []
    const recents = local.model.recent()

    function toOptions(items: typeof favorites, category: string) {
      if (!showSections) return []
      return items.flatMap((item) => {
        const provider = sync.data.provider.find((provider) => provider.id === item.providerID)
        if (!provider) return []
        const model = provider.models[item.modelID]
        if (!model) return []
        return [
          {
            key: item,
            value: { providerID: provider.id, modelID: model.id },
            title: model.name ?? item.modelID,
            description: provider.name,
            category,
            disabled: provider.id === "opencode" && model.id.includes("-nano"),
            footer: model.cost?.input === 0 && provider.id === "opencode" ? "Free" : undefined,
            onSelect: () => {
              onSelect(provider.id, model.id)
            },
          },
        ]
      })
    }

    const favoriteOptions = toOptions(favorites, "Favorites")
    const recentOptions = toOptions(
      recents.filter(
        (item) => !favorites.some((fav) => fav.providerID === item.providerID && fav.modelID === item.modelID),
      ),
      "Recent",
    )

    const providerOptions = pipe(
      sync.data.provider,
      sortBy(
        (provider) => provider.id !== "opencode",
        (provider) => provider.name,
      ),
      flatMap((provider) =>
        pipe(
          provider.models,
          entries(),
          filter(([_, info]) => info.status !== "deprecated"),
          filter(([_, info]) => (props.providerID ? info.providerID === props.providerID : true)),
          map(([model, info]) => ({
            value: { providerID: provider.id, modelID: model },
            title: info.name ?? model,
            releaseDate: info.release_date,
            description: favorites.some((item) => item.providerID === provider.id && item.modelID === model)
              ? "(Favorite)"
              : undefined,
            category: connected() ? provider.name : undefined,
            disabled: provider.id === "opencode" && model.includes("-nano"),
            footer: info.cost?.input === 0 && provider.id === "opencode" ? "Free" : undefined,
            onSelect() {
              onSelect(provider.id, model)
            },
          })),
          filter((option) => {
            if (!showSections) return true
            if (
              favorites.some(
                (item) => item.providerID === option.value.providerID && item.modelID === option.value.modelID,
              )
            )
              return false
            if (
              recents.some(
                (item) => item.providerID === option.value.providerID && item.modelID === option.value.modelID,
              )
            )
              return false
            return true
          }),
          (options) => sortModelOptions(options, props.providerID !== undefined),
        ),
      ),
    )

    const popularProviders = !connected()
      ? pipe(
          providers(),
          map((option) => ({
            ...option,
            category: "Popular providers",
          })),
          take(6),
        )
      : []

    const scope = role()
    const inheritOption = {
      value: undefined as { providerID: string; modelID: string } | undefined,
      title: scope === "all" ? "Inherit primary" : `Inherit (clear ${scope})`,
      description: scope === "all" ? "Use primary model" : `Clear ${scope} pin, fall back to global`,
      category: showSections ? "Subagent" : undefined,
      onSelect() {
        onInherit()
      },
    }

    if (needle) {
      return [
        inheritOption,
        ...sortModelOptions(
          fuzzysort.go(needle, providerOptions, { keys: ["title", "category"] }).map((x) => x.obj),
          false,
        ),
        ...fuzzysort.go(needle, popularProviders, { keys: ["title"] }).map((x) => x.obj),
      ]
    }

    return [
      ...roleOptions(),
      inheritOption,
      ...favoriteOptions,
      ...recentOptions,
      ...providerOptions,
      ...popularProviders,
    ]
  })

  const provider = createMemo(() =>
    props.providerID ? sync.data.provider.find((item) => item.id === props.providerID) : null,
  )

  const title = createMemo(() => {
    const value = provider()
    const base = !value ? "Subagent model" : value.name
    const scope = role()
    return scope === "all" ? `${base} (all)` : `${base} (${scope})`
  })

  function onSelect(providerID: string, modelID: string) {
    local.subagentModel.set({ providerID, modelID }, roleScope())
    dialog.clear()
  }

  function onInherit() {
    local.subagentModel.clear(roleScope())
    dialog.clear()
  }

  return (
    <DialogSelect<ReturnType<typeof options>[number]["value"]>
      options={options()}
      actions={[
        {
          command: "model.dialog.provider",
          title: connected() ? "Connect provider" : "View all providers",
          onTrigger() {
            dialog.replace(() => <DialogProvider />)
          },
        },
        {
          command: "model.dialog.favorite",
          title: "Favorite",
          hidden: !connected(),
          onTrigger: (option) => {
            local.model.toggleFavorite(option.value as { providerID: string; modelID: string })
          },
        },
      ]}
      onFilter={setQuery}
      flat={true}
      skipFilter={true}
      title={title()}
      current={local.subagentModel.current(roleScope())}
    />
  )
}

export function sortModelOptions<T extends { footer?: string; releaseDate: string | number; title: string }>(
  options: T[],
  newestFirst: boolean,
) {
  if (newestFirst) return sortBy(options, [(option) => option.releaseDate, "desc"], (option) => option.title)
  return sortBy(
    options,
    (option) => option.footer !== "Free",
    [(option) => option.releaseDate, "desc"],
    (option) => option.title,
  )
}
