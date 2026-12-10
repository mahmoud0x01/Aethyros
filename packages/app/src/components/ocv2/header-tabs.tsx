import { SegmentedControlV2, SegmentedControlItemV2 } from "@opencode-ai/ui/v2/segmented-control-v2"
import { useLanguage } from "@/context/language"
import { useSessionLayout } from "@/pages/session/session-layout"

export function Ocv2HeaderTabs() {
  const language = useLanguage()
  const { tabs, view } = useSessionLayout()
  return (
    <SegmentedControlV2
      class="ocv2-header-tabs"
      value={view().reviewPanel.opened() ? (tabs().active() === "context" ? "context" : "review") : "session"}
      aria-label={language.t("session.tab.session")}
      onChange={(value) => {
        if (value === "session") {
          view().reviewPanel.close()
          return
        }
        if (!value) return
        tabs().setActive(value)
        view().reviewPanel.open()
      }}
    >
      <SegmentedControlItemV2 value="session">{language.t("session.tab.session")}</SegmentedControlItemV2>
      <SegmentedControlItemV2 value="review">{language.t("session.tab.review")}</SegmentedControlItemV2>
      <SegmentedControlItemV2 value="context">{language.t("session.tab.context")}</SegmentedControlItemV2>
    </SegmentedControlV2>
  )
}
