import { Popover as Kobalte } from "@kobalte/core/popover"
import { Component, ComponentProps, createMemo, For, JSX } from "solid-js"
import { createStore } from "solid-js/store"
import { SUBAGENT_ROLES, useLocal } from "@/context/local"
import { useDialog } from "@opencode-ai/ui/context/dialog"
import { popularProviders } from "@/hooks/use-providers"
import { Dialog } from "@opencode-ai/ui/dialog"
import { List } from "@opencode-ai/ui/list"
import { useLanguage } from "@/context/language"
import { matchesModelSearch } from "./dialog-select-model-search"
import "./dialog-select-subagent-model.css"

type SubagentState = ReturnType<typeof useLocal>["subagentModel"]
type ModelState = ReturnType<typeof useLocal>["model"]
type ModelItem = ReturnType<ModelState["list"]>[number]

type ModelRow = { kind: "model"; item: ModelItem }
type Row = { kind: "inherit" } | ModelRow

const inheritKey = "subagent:inherit"
const rowKey = (row: Row) => (row.kind === "inherit" ? inheritKey : `${row.item.provider.id}:${row.item.id}`)
const displayName = (item: ModelItem) => item.name || item.id

const normalizeRole = (value: unknown): string | undefined => {
  if (typeof value !== "string") return undefined
  const role = value.trim().toLowerCase()
  if (!role || role === "all") return undefined
  return (SUBAGENT_ROLES as readonly string[]).includes(role) ? role : undefined
}

const roleLabelKey = (role: string) => `dialog.subagent.model.role.${role}` as const

const groupProviderID = (group: { category: string; items: Row[] }) => {
  const first = group.items.find((row): row is ModelRow => row.kind === "model")
  return first?.item.provider.id ?? ""
}

const sortSubagentGroups = (a: { category: string; items: Row[] }, b: { category: string; items: Row[] }) => {
  if (a.category === "") return -1
  if (b.category === "") return 1
  const aProvider = groupProviderID(a)
  const bProvider = groupProviderID(b)
  if (popularProviders.includes(aProvider) && !popularProviders.includes(bProvider)) return -1
  if (!popularProviders.includes(aProvider) && popularProviders.includes(bProvider)) return 1
  return popularProviders.indexOf(aProvider) - popularProviders.indexOf(bProvider)
}

const SubagentList: Component<{
  subagent?: SubagentState
  sessionID?: string
  initialRole?: string
  onSelect: () => void
  onRoleChange?: (role: string | undefined) => void
}> = (props) => {
  const local = useLocal()
  const language = useLanguage()
  const subagent = () => props.subagent ?? local.subagentModel
  const model = local.model
  const [state, setState] = createStore({ role: normalizeRole(props.initialRole) })
  const selectedRole = () => state.role

  const selectRole = (role: string | undefined) => {
    setState("role", role)
    props.onRoleChange?.(role)
  }

  // Display names resolve through the primary model list with raw-ID fallback.
  const rows = createMemo<Row[]>(() => [
    { kind: "inherit" },
    ...model
      .list()
      .filter((item) => model.visible({ modelID: item.id, providerID: item.provider.id }))
      .map((item): Row => ({ kind: "model", item })),
  ])

  const current = () => {
    const value = subagent().current(props.sessionID, selectedRole())
    if (!value) return rows()[0]
    return rows().find((row) => rowKey(row) === `${value.providerID}:${value.modelID}`)
  }

  const roleSummary = (role: string | undefined) => {
    const parsed = subagent().parsed(props.sessionID, role)
    return parsed.model
  }

  const select = (row: Row | undefined) => {
    if (!row) return
    const role = selectedRole()
    if (row.kind === "inherit") subagent().clear(props.sessionID, role)
    else subagent().set({ providerID: row.item.provider.id, modelID: row.item.id }, props.sessionID, role)
    if (!role) props.onSelect()
  }

  return (
    <div
      data-component="subagent-model-list"
      // Solid portals bubble mouse events through the composer owner. Keep its
      // editor-focus handler from dismissing the picker before role clicks land.
      onMouseDown={(event) => event.stopPropagation()}
    >
      <div data-slot="subagent-model-scope">
        <span>{language.t("dialog.subagent.model.select.title")}</span>
        <strong>{language.t(selectedRole() ? roleLabelKey(selectedRole()!) : "dialog.subagent.model.role.all")}</strong>
      </div>
      <div data-slot="subagent-model-roles">
        <button
          type="button"
          data-role="all"
          title={`${language.t("dialog.subagent.model.role.all")}: ${roleSummary(undefined)}`}
          aria-pressed={selectedRole() === undefined}
          class="px-2 py-1 rounded text-12-regular border border-border-base inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden"
          classList={{ "bg-surface-stronger border-border-strong": selectedRole() === undefined }}
          onClick={() => selectRole(undefined)}
        >
          <span class="shrink-0">{language.t("dialog.subagent.model.role.all")}</span>
          <span class="min-w-0 max-w-28 truncate text-text-weak">· {roleSummary(undefined)}</span>
        </button>
        <For each={[...SUBAGENT_ROLES]}>
          {(role) => (
            <button
              type="button"
              data-role={role}
              title={`${language.t(roleLabelKey(role))}: ${roleSummary(role)}`}
              aria-pressed={selectedRole() === role}
              class="px-2 py-1 rounded text-12-regular border border-border-base inline-flex min-w-0 max-w-full items-center gap-1 overflow-hidden"
              classList={{ "bg-surface-stronger border-border-strong": selectedRole() === role }}
              onClick={() => selectRole(role)}
            >
              <span class="shrink-0">{language.t(roleLabelKey(role))}</span>
              <span class="min-w-0 max-w-28 truncate text-text-weak">· {roleSummary(role)}</span>
            </button>
          )}
        </For>
      </div>
      <List
        class="px-3"
        search={{ placeholder: language.t("dialog.subagent.model.select.search"), autofocus: true }}
        emptyMessage={language.t("dialog.subagent.model.select.empty")}
        key={rowKey}
        items={(filter) => {
          const query = filter.trim()
          return rows().filter(
            (row) =>
              row.kind === "inherit" ||
              matchesModelSearch(query, [displayName(row.item), row.item.id, row.item.provider.name]),
          )
        }}
        skipFilter={() => true}
        current={current()}
        groupBy={(row) => (row.kind === "inherit" ? "" : row.item.provider.name)}
        sortBy={(a, b) => {
          if (a.kind === "inherit") return -1
          if (b.kind === "inherit") return 1
          return displayName(a.item).localeCompare(displayName(b.item))
        }}
        sortGroupsBy={sortSubagentGroups}
        onSelect={(row) => select(row)}
      >
        {(row) =>
          row.kind === "inherit" ? (
            <div class="w-full flex flex-col items-start text-13-regular">
              <span class="truncate">{language.t("dialog.subagent.model.select.inherit")}</span>
              <span class="truncate text-12-regular text-text-weak">
                {language.t("dialog.subagent.model.select.inherit.description")}
              </span>
            </div>
          ) : (
            <div class="w-full flex items-center gap-x-2 text-13-regular">
              <span class="truncate">{displayName(row.item)}</span>
            </div>
          )
        }
      </List>
    </div>
  )
}

type SubagentSelectorTriggerProps = Omit<ComponentProps<typeof Kobalte.Trigger>, "as" | "ref">
type SubagentSelectorTrigger = (props: SubagentSelectorTriggerProps) => JSX.Element
type Dismiss = "escape" | "outside" | "select"

export function SubagentModelSelectorPopover(props: {
  subagent?: SubagentState
  sessionID?: string
  initialRole?: string
  trigger: SubagentSelectorTrigger
  onClose?: (cause: "escape" | "select") => void
}) {
  const [store, setStore] = createStore<{
    open: boolean
    dismiss: Dismiss | null
    role: string | undefined
  }>({
    open: false,
    dismiss: null,
    role: normalizeRole(props.initialRole),
  })
  const language = useLanguage()

  const close = (dismiss: Dismiss) => {
    setStore("dismiss", dismiss)
    setStore("open", false)
  }

  return (
    <Kobalte
      open={store.open}
      onOpenChange={(next) => {
        if (next) setStore("dismiss", null)
        setStore("open", next)
      }}
      modal={false}
      placement="top-start"
      gutter={4}
    >
      <Kobalte.Trigger as={props.trigger} />
      <Kobalte.Portal>
        <Kobalte.Content
          data-component="subagent-model-popover"
          class="p-2 rounded-md border border-border-base bg-surface-raised-stronger-non-alpha shadow-md z-50 outline-none"
          onPointerDown={(event) => event.stopPropagation()}
          onEscapeKeyDown={(event) => {
            close("escape")
            event.preventDefault()
            event.stopPropagation()
          }}
          onPointerDownOutside={() => close("outside")}
          onFocusOutside={() => close("outside")}
          onCloseAutoFocus={(event) => {
            const dismiss = store.dismiss
            if (dismiss === "outside") event.preventDefault()
            if (dismiss === "escape" || dismiss === "select") {
              event.preventDefault()
              props.onClose?.(dismiss)
            }
            setStore("dismiss", null)
          }}
        >
          <Kobalte.Title class="sr-only">{language.t("dialog.subagent.model.select.title")}</Kobalte.Title>
          <SubagentList
            subagent={props.subagent}
            sessionID={props.sessionID}
            initialRole={store.role}
            onRoleChange={(role) => setStore("role", role)}
            onSelect={() => close("select")}
          />
        </Kobalte.Content>
      </Kobalte.Portal>
    </Kobalte>
  )
}

export const DialogSelectSubagentModel: Component<{
  subagent?: SubagentState
  sessionID?: string
  initialRole?: string
}> = (props) => {
  const dialog = useDialog()
  const language = useLanguage()

  return (
    <Dialog title={language.t("dialog.subagent.model.select.title")}>
      <SubagentList
        subagent={props.subagent}
        sessionID={props.sessionID}
        initialRole={props.initialRole}
        onSelect={() => dialog.close()}
      />
      <div class="ml-3 mt-5 mb-6 self-start text-12-regular text-text-weak">
        {language.t("dialog.subagent.model.select.inherit.description")}
      </div>
    </Dialog>
  )
}
