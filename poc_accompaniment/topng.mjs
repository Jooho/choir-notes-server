import { createRequire } from 'module'; const { chromium } = createRequire(import.meta.url)('playwright');
import fs from 'fs';
const b = await chromium.launch(); const p = await b.newPage({ viewport: { width: 2100, height: 2970 } });
for (const f of fs.readdirSync('pages').filter((f) => f.endsWith('.svg'))) {
  const svg = fs.readFileSync('pages/' + f, 'utf8');
  await p.setContent(`<html><body style="margin:0;background:#fff"><style>svg{width:2100px;height:2970px}</style>${svg}</body></html>`);
  await p.screenshot({ path: 'pages/' + f.replace('.svg', '.png'), type: 'png' });
}
await b.close();
