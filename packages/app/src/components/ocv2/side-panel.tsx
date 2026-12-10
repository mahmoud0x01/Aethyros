import { createMemo, Show, type JSX } from "solid-js"
import { SegmentedControlV2, SegmentedControlItemV2 } from "@opencode-ai/ui/v2/segmented-control-v2"
import FileTree from "@/components/file-tree"
import { SessionContextTab } from "@/components/session"
import { useFile } from "@/context/file"
import { useLanguage } from "@/context/language"
import { useSessionLayout } from "@/pages/session/session-layout"
import { FileTabContent } from "@/pages/session/file-tabs"

export function Ocv2SidePanel(props: { reviewPanel: () => JSX.Element }) {
  const language = useLanguage()
  const file = useFile()
  const { tabs } = useSessionLayout()
  const active = createMemo(() => tabs().active() ?? "review")
  const fileTab = createMemo(() => (active().startsWith("file://") ? active() : undefined))
  const selected = () => (active() === "context" ? "context" : active() === "files" || fileTab() ? "files" : "review")
  return (
    <aside id="review-panel" class="ocv2-side-panel" aria-label={language.t("session.panel.reviewAndFiles")}>
      <SegmentedControlV2
        value={selected()}
        aria-label={language.t("session.panel.reviewAndFiles")}
        onChange={(value) => {
          if (value) tabs().setActive(value)
        }}
      >
        <SegmentedControlItemV2 value="review">{language.t("session.tab.review")}</SegmentedControlItemV2>
        <SegmentedControlItemV2 value="files">{language.t("ocv2.panel.files")}</SegmentedControlItemV2>
        <SegmentedControlItemV2 value="context">{language.t("session.tab.context")}</SegmentedControlItemV2>
      </SegmentedControlV2>
      <div class="ocv2-side-content">
        <Show when={selected() === "review"}>{props.reviewPanel()}</Show>
        <Show when={selected() === "context"}>
          <SessionContextTab />
        </Show>
        <Show when={selected() === "files"}>
          <Show
            when={fileTab()}
            keyed
            fallback={
              <div id="file-tree-panel">
                <h2>{language.t("ocv2.panel.files")}</h2>
                <FileTree
                  path=""
                  draggable={false}
                  onFileClick={(node) => {
                    void file.load(node.path)
                    void tabs().open(file.tab(node.path))
                    tabs().setActive(file.tab(node.path))
                  }}
                />
                <p>{language.t("session.files.selectToOpen")}</p>
              </div>
            }
          >
            {(tab) => (
              <div class="ocv2-open-file">
                <button type="button" class="ocv2-chip" onClick={() => tabs().setActive("files")}>
                  {language.t("ocv2.panel.files")}
                </button>
                <FileTabContent tab={tab} />
              </div>
            )}
          </Show>
        </Show>
      </div>
    </aside>
  )
}
