// Скриншоты поднятого стека для артефактов CI: «зашёл и посмотрел».
import { chromium } from 'playwright';
import { mkdir } from 'node:fs/promises';

const out = 'artifacts/screens';
await mkdir(out, { recursive: true });

const pages = [
  ['lampa', 'http://127.0.0.1:9118/'],
  ['watch_together', 'http://127.0.0.1:9118/watch_together/'],
  ['jackett', 'http://127.0.0.1:9117/UI/Dashboard'],
  ['localfilms_health', 'http://127.0.0.1:8099/localfilms/health'],
  ['hlsx_health', 'http://127.0.0.1:8090/health'],
];

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
for (const [name, url] of pages) {
  try {
    await page.goto(url, { waitUntil: 'domcontentloaded', timeout: 45000 });
    await page.waitForTimeout(4000);
  } catch (e) {
    console.log(`warn: ${name}: ${e.message.split('\n')[0]}`);
  }
  try {
    await page.screenshot({ path: `${out}/${name}.png` });
    console.log(`shot: ${name}`);
  } catch (e) {
    console.log(`warn: screenshot ${name}: ${e.message.split('\n')[0]}`);
  }
}
await browser.close();
