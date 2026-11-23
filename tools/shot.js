// node tools/shot.js <out.png> <url> [waitMs] [width] [height]
const { chromium } = require('playwright');
(async () => {
  const [out, url, wait = '4000', w = '1500', h = '900'] = process.argv.slice(2);
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: +w, height: +h }, deviceScaleFactor: 1 });
  await p.goto(url, { waitUntil: 'networkidle' }).catch(() => {});
  await p.waitForTimeout(+wait);
  await p.screenshot({ path: out, fullPage: false });
  await b.close();
})();
