const { chromium } = require('../../../app/frontend/node_modules/playwright')
const { pathToFileURL } = require('node:url')
const path = require('node:path')
const dir = path.resolve(__dirname, '../../../evidence/K1')
async function capture() {
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({ viewport: { width: 1100, height: 720 } })
    await page.goto(pathToFileURL(path.join(dir,'compare.html')).href)
    if (await page.locator('article').count() !== 90) throw Error('Missing results')
    for (const [name, arm] of [['before','B'],['after','D']]) {
      const row = page.locator('#'+arm+'-163')
      await row.locator('summary').last().click()
      await row.evaluate(node => node.scrollIntoView())
      await page.screenshot({path: path.join(dir,name+'.png')})
    }
    for (const width of [390,820,1152,1440]) {
      await page.setViewportSize({width,height:800})
      if (await page.evaluate(() => document.body.scrollWidth > innerWidth)) throw Error('Overflow')
    }
  } finally { await browser.close() }
}
capture().catch(error => {console.error(error);process.exitCode=1})
