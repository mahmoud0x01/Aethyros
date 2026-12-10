import { Show, createMemo } from "solid-js"
import { useLanguage } from "@/context/language"
import { useSettings } from "@/context/settings"
import { useSync } from "@/context/sync"
import { useSDK } from "@/context/sdk"
import { useProviders } from "@/hooks/use-providers"
import { useSessionLayout } from "@/pages/session/session-layout"
import { getSessionContext } from "@/components/session/session-context-metrics"

/** ocv2: live composer status row — Tokens / Usage / Total Cost bound to the
 * same session metrics the context panel uses. Never static values. */
export function Ocv2StatusRow() {
  const language = useLanguage()
  const settings = useSettings()
  const sync = useSync()
  const sdk = useSDK()
  const providers = useProviders(() => sdk().directory)
  const { params } = useSessionLayout()

  const messages = createMemo(() => (params.id ? (sync().data.message[params.id] ?? []) : []))
  const info = createMemo(() => (params.id ? sync().session.get(params.id) : undefined))
  const usd = createMemo(() => new Intl.NumberFormat(language.intl(), { style: "currency", currency: "USD" }))
  const context = createMemo(() => getSessionContext(messages(), [...providers.all().values()]))
  const cost = createMemo(() => usd().format(info()?.cost ?? 0))
  const tokens = createMemo(() => (context()?.total ?? 0).toLocaleString(language.intl()))
  const usage = createMemo(() => context()?.usage ?? 0)

  return (
    <Show when={settings.general.v2Design() && params.id}>
      <div class="ocv2-status-row">
        <span class="ocv2-status-hint">{language.t("ocv2.composer.hint")}</span>
        <span>
          {language.t("context.usage.tokens")} <b>{tokens()}</b>
        </span>
        <span class="ocv2-usage">
          {language.t("context.usage.usage")} <b>{usage()}%</b>
          <span class="ocv2-usage-meter" aria-hidden="true">
            <i style={{ width: `${Math.max(0, Math.min(100, usage()))}%` }} />
          </span>
        </span>
        <span>
          {language.t("context.stats.totalCost")} <b>{cost()}</b>
        </span>
      </div>
    </Show>
  )
}
