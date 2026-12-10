// Moss i18n registry (shell-owned).
//
// Every board contributes English labels through its own `<area>-strings.ts`
// file next to this one, following the pattern required of wave-2 agents:
//
//   // wave-2 owner: <area> — moss i18n strings (keys prefixed moss.<area>…)
//   export const strings = {
//     "moss.<area>.label.key": "English copy",
//   } as const satisfies Record<string, string>
//
// The merged catalog below is spread into `src/i18n/en.ts` under the comment
// "moss i18n registry (shell-owned)" so keys are typed for `language.t` and
// English stays the runtime fallback for untranslated locales.
import { strings as gatesStrings } from "./gates-strings"
import { strings as homeStrings } from "./home-strings"
import { strings as overlaysStrings } from "./overlays-strings"
import { strings as panelsStrings } from "./panels-strings"
import { strings as railStrings } from "./rail-strings"
import { strings as sessionStrings } from "./session-strings"
import { strings as shellStrings } from "./shell-strings"

export const mossStrings = {
  ...gatesStrings,
  ...homeStrings,
  ...overlaysStrings,
  ...panelsStrings,
  ...railStrings,
  ...sessionStrings,
  ...shellStrings,
}
