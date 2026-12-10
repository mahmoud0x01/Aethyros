import { createEffect, createMemo, For, onCleanup, onMount, Show } from "solid-js"
import { createStore } from "solid-js/store"
import { createQuery } from "@tanstack/solid-query"
import { Dialog } from "@opencode-ai/ui/dialog"
import { useDialog } from "@opencode-ai/ui/context/dialog"
import { File, type FileSearchHandle } from "@opencode-ai/session-ui/file"
import { resolveFileDiff } from "@opencode-ai/session-ui/session-diff"
import { useLanguage } from "@/context/language"
import { useServerSDK } from "@/context/server-sdk"
import { MossIcon } from "../icon"

export type ReaderFile = { file: string; patch?: string; additions?: number; deletions?: number }
const previewLimit = 1_000_000

// The existing code viewer owns syntax workers, line numbers, search and
// virtualization. Only the selected file is fetched and mounted here.
export function FileReader(props: { directory: string; owner: string; files: ReaderFile[]; initial: string; changes?: boolean }) {
  const language = useLanguage(), sdk = useServerSDK(), dialog = useDialog()
  const owner = `${sdk().scope}:${props.owner}:${props.directory}`
  const [view, setView] = createStore({ selected: props.initial, changes: !!props.changes, split: false, wrap: false, filter: "", wide: false, copied: false })
  let search: FileSearchHandle | null = null
  let copied: ReturnType<typeof setTimeout> | undefined
  createEffect(() => { if (`${sdk().scope}:${props.owner}:${props.directory}` !== owner) dialog.close() })
  onMount(() => {
    const media = matchMedia("(min-width: 850px)")
    const update = () => setView("wide", media.matches)
    update(); media.addEventListener("change", update)
    onCleanup(() => media.removeEventListener("change", update))
  })
  onCleanup(() => { if (copied) clearTimeout(copied) })
  const selected = createMemo(() => props.files.find(file => file.file === view.selected))
  const content = createQuery(() => {
    const server = sdk(), directory = props.directory, file = view.selected
    const client = server.createClient({ directory, throwOnError: true })
    return { queryKey: [server.scope, "moss-file-content", directory, file], enabled: !!file && !view.changes,
      staleTime: 15_000, queryFn: async () => (await client.file.read({ path: file })).data }
  })
  const patch = () => selected()?.patch
  const large = () => view.changes ? (patch()?.length ?? 0) > previewLimit : (content.data?.content.length ?? 0) > previewLimit
  const diff = createMemo(() => view.changes && patch() && !large() ? resolveFileDiff({ file: view.selected, patch: patch() }) : undefined)
  const text = () => view.changes ? patch() ?? "" : content.data?.content ?? ""
  const binary = () => !view.changes && (content.data?.type === "binary" || content.data?.encoding === "base64")
  const files = createMemo(() => props.files.filter(file => file.file.toLowerCase().includes(view.filter.toLowerCase())))
  const select = (file: ReaderFile) => { setView({ selected: file.file, changes: view.changes && !!file.patch, copied: false }) }
  const copy = async () => {
    const file = view.selected
    const success = await navigator.clipboard.writeText(file).then(() => true, () => false)
    if (!success || view.selected !== file) return
    setView("copied", true)
    if (copied) clearTimeout(copied)
    copied = setTimeout(() => setView("copied", false), 1500)
  }
  return <Dialog title={language.t("moss.reader.title")} size="x-large" class="moss-file-reader">
    <div class="moss-reader-layout">
      <nav class="moss-reader-nav" aria-label={language.t("moss.panels.tab.files")}>
        <label class="moss-file-filter"><MossIcon name="search" /><input aria-label={language.t("moss.reader.filter")} placeholder={language.t("moss.reader.filter")} value={view.filter} onInput={event => setView("filter", event.currentTarget.value)} /></label>
        <div class="moss-reader-file-list"><For each={files()}>{file => <button type="button" class="moss-file-row" classList={{ selected: file.file === view.selected }} aria-current={file.file === view.selected ? "true" : undefined} onClick={() => select(file)} title={file.file}>
          <MossIcon name="file" /><span>{file.file.split("/").at(-1)}<small>{file.file.includes("/") ? file.file.split("/").slice(0,-1).join("/") : ""}</small></span>
          <Show when={file.additions || file.deletions}><span class="chg"><span class="pl">+{file.additions ?? 0}</span><span class="mi">−{file.deletions ?? 0}</span></span></Show>
        </button>}</For></div>
      </nav>
      <section class="moss-reader-main" aria-label={view.selected}>
        <header class="moss-reader-file-heading"><MossIcon name="file" /><div><strong>{view.selected.split("/").at(-1)}</strong><small title={view.selected}>{view.selected}</small></div>
          <button class="icon-btn" type="button" aria-label={language.t(view.copied ? "moss.reader.copied" : "moss.reader.copyPath")} onClick={() => void copy()}><MossIcon name={view.copied ? "check" : "copy"} /></button>
        </header>
        <div class="moss-reader-toolbar">
          <div class="seg"><button type="button" classList={{on: !view.changes}} onClick={() => setView("changes",false)}>{language.t("moss.reader.contents")}</button><Show when={patch() || props.changes}><button type="button" classList={{on:view.changes}} disabled={!patch()} onClick={() => setView("changes",true)}>{language.t("moss.reader.changes")}</button></Show></div>
          <div class="moss-reader-view-tools">
            <Show when={view.changes && view.wide && !large()}><button type="button" aria-pressed={view.split} class="chip" onClick={() => setView("split", !view.split)}>{language.t(view.split ? "moss.reader.split" : "moss.reader.unified")}</button></Show>
            <button type="button" aria-pressed={view.wrap} class="chip" onClick={() => setView("wrap", !view.wrap)}>{language.t("moss.reader.wrap")}</button>
            <button type="button" class="icon-btn" aria-label={language.t("moss.reader.find")} onClick={() => search?.focus()} disabled={binary() || (!view.changes && !content.data)}><MossIcon name="search" /></button>
          </div>
        </div>
        <Show when={!view.changes && content.isPending}><p class="moss-reader-notice" role="status">{language.t("common.loading")}</p></Show>
        <Show when={!view.changes && content.error}><div class="moss-reader-notice" role="alert"><p>{content.error?.message}</p><button type="button" class="chip" onClick={() => void content.refetch()}>{language.t("moss.panels.files.refresh")}</button></div></Show>
        <Show when={!view.changes && content.isFetching && !!content.data}><p class="moss-reader-notice" role="status">{language.t("moss.reader.refreshing")}</p></Show>
        <Show when={large()}><p class="moss-reader-notice">{language.t("moss.reader.truncated", { count: previewLimit })}</p></Show>
        <div class="moss-reader-code" data-reader-mode={view.changes ? "diff" : "text"}>
          <Show when={!binary()} fallback={<div class="moss-reader-empty"><MossIcon name="file" /><p>{language.t("moss.panels.files.binary")}</p></div>}>
            <Show when={!view.changes || patch()} fallback={<p class="moss-reader-notice">{language.t("moss.panels.empty.diff")}</p>}>
            <Show when={view.changes || (!!content.data && !content.error)}>
              <Show when={view.changes && diff()} fallback={<File mode="text" file={{ name:view.selected, contents:text().slice(0,previewLimit) }} overflow={view.wrap ? "wrap" : "scroll"} search={{register: value => {search=value}}} />}>{value => <File mode="diff" fileDiff={value()} diffStyle={view.split && view.wide ? "split" : "unified"} overflow={view.wrap ? "wrap" : "scroll"} virtualize search={{register: value => {search=value}}} />}</Show>
            </Show>
            </Show>
          </Show>
        </div>
      </section>
    </div>
  </Dialog>
}
