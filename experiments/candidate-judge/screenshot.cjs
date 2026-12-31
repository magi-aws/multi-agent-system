const { chromium } = require('../../../app/frontend/node_modules/playwright')
const path = require('node:path')
const { pathToFileURL } = require('node:url')
const dir = path.resolve(__dirname, '../../../evidence/J1')

async function capture() {
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
    await page.goto(pathToFileURL(path.join(dir,'compare.html')).href)
    for (const [name, version] of [['before','v1'],['after','v2']]) {
      const section = page.locator('#web-03-'+version)
      await section.evaluate(node => node.scrollIntoView())
      await page.screenshot({path: path.join(dir,name+'.png')})
      await section.locator('summary').first().click()
      if (!await section.locator('pre').first().isVisible()) throw Error('details hidden')
    }
  } finally {
    await browser.close()
  }
}
capture().catch(error => {console.error(error);process.exitCode=1})
