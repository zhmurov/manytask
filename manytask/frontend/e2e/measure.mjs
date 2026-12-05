import {chromium} from '@playwright/test';

const browser = process.env.MANYTASK_BROWSER_WS
  ? await chromium.connect(process.env.MANYTASK_BROWSER_WS, {exposeNetwork: '<loopback>'})
  : await chromium.launch({channel: process.env.MANYTASK_BROWSER_CHANNEL || undefined});
const baseURL = process.env.MANYTASK_UI_BASE_URL || 'http://127.0.0.1:8187';

async function measure(path, ready) {
  const samples = [];
  for (let run = 0; run < 5; run++) {
    const context = await browser.newContext({baseURL, viewport: {width: 1280, height: 900}});
    const page = await context.newPage();
    const failedRequests = [];
    page.on('requestfailed', request => failedRequests.push(request.url()));
    await context.request.get('/__fixture/session/teacher');
    const start = performance.now();
    await page.goto(path, {waitUntil: 'load'});
    await page.locator(ready).filter({visible: true}).first().waitFor();
    await page.evaluate(() => document.fonts.ready);
    samples.push({
      readyMs: Math.round(performance.now() - start),
      failedRequests,
      ...await page.evaluate(() => {
        const timings = performance.getEntriesByType('resource').filter(entry => ['script', 'link', 'css'].includes(entry.initiatorType));
        // A cross-origin server may omit Timing-Allow-Origin, resulting in zero transferSize.
        const firstParty = timings.filter(entry => new URL(entry.name).origin === location.origin);
        return {
          firstPartyBytes: firstParty.reduce((sum, entry) => sum + entry.transferSize, 0),
          thirdPartyRequests: timings.length - firstParty.length,
          focus: Array.from(document.querySelectorAll('a[href], button, input, select'))
            .filter(element => element.getClientRects().length && element.tabIndex >= 0)
            .slice(0, 7).map(element => element.getAttribute('aria-label') || element.textContent.trim() || element.id),
        };
      }),
    });
    await context.close();
  }
  return samples;
}

try {
  const page = process.argv[2] || '/';
  const selector = process.argv[3] || '.course-list a';
  console.log(JSON.stringify({page, samples: await measure(page, selector)}, null, 2));
} finally {
  await browser.close();
}
