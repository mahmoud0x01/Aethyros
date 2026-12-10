import type { QuestionInfo } from "@opencode-ai/sdk/v2"
export function questionAnswers(questions: QuestionInfo[], picks: Record<number,string[]>, custom: Record<number,string>) {
  return questions.map((question,index) => {
    const valid=[...new Set(picks[index]??[])].filter(label=>question.options.some(option=>option.label===label))
    const selected=question.multiple?valid:valid.slice(0,1)
    const own=question.custom!==false?custom[index]?.trim():undefined
    return own?(question.multiple?[...selected,own]:[own]):selected
  })
}
