import { expect, type Page } from "@playwright/test"
export type BenchmarkLayout = "moss" | "legacy"
export function layoutAdapter(page: Page, layout: BenchmarkLayout) {
  const moss = layout === "moss"
  const viewport = moss ? page.locator('#ses .tl') : page.locator('.scroll-view__viewport').filter({ has: page.locator('[data-timeline-row]') })
  return {
    viewport,
    part: (id: string) => viewport.locator(moss ? `[data-part-id="${id}"]` : `[data-timeline-part-id="${id}"]`),
    async ready(title: string, messageID: string, previousIDs: string[] = []) {
      const heading = moss ? page.locator('#ses .hd h1') : page.getByRole('heading', { name: title, exact: true, level: 1 })
      await expect(heading).toHaveText(title)
      await expect(viewport).toBeVisible()
      await expect.poll(() => viewport.evaluate((root, input) => {
        const view=root.getBoundingClientRect(), previous=new Set(input.previousIDs)
        const visible=[...root.querySelectorAll<HTMLElement>('[data-message-id]')].filter(e=>{const r=e.getBoundingClientRect();return r.height>0&&r.bottom>view.top&&r.top<view.bottom})
        return visible.some(e=>e.dataset.messageId===input.messageID)&&visible.every(e=>!previous.has(e.dataset.messageId!))
      }, {messageID,previousIDs})).toBe(true)
    },
    async tab(title: string, href: string) {
      const titled=page.locator('nav.tabs').getByRole('button', {name:title,exact:true})
      const id=href.split('/').at(-1)!
      const tab=moss?(await titled.count()===1?titled:page.locator('nav.tabs').getByRole('button',{name:id,exact:true})):page.locator(`[data-slot="titlebar-tabs"] a[href="${href}"]`)
      await expect(tab).toHaveCount(1)
      await tab.click()
      await expect.poll(() => new URL(page.url()).pathname).toBe(href)
      if(moss)await expect.poll(async()=>[title,id].includes((await page.locator('nav.tabs .tab.on').textContent())?.trim()||'')).toBe(true)

    },
    async settled() {
      await expect.poll(() => viewport.evaluate(root => Math.abs(root.scrollHeight-root.clientHeight-root.scrollTop))).toBeLessThanOrEqual(2)

    },
  }
}
