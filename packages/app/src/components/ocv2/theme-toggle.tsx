import { useTheme } from "@opencode-ai/ui/theme/context"
import { useLanguage } from "@/context/language"

export function Ocv2ThemeToggle() {
  const theme = useTheme()
  const language = useLanguage()
  return (
    <button
      type="button"
      class="ocv2-thread-theme"
      aria-label={language.t("command.theme.cycle")}
      onClick={() => theme.setColorScheme(theme.mode() === "dark" ? "light" : "dark")}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z" />
      </svg>
    </button>
  )
}
