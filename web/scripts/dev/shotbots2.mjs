// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { chromium } from "playwright-core";
const OUT = "/Volumes/Projetos/nexus-platform/screenshots";
const browser = await chromium.launch({ headless: true, channel: "chrome" });
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
await page.goto("http://127.0.0.1:18900/", { waitUntil: "networkidle", timeout: 20000 });
await page.evaluate(() => { localStorage.setItem("nxp-theme", "dark"); document.documentElement.dataset.theme = "dark"; });
await page.fill('input[type="email"]', "teste@nexus.local");
await page.fill('input[type="password"]', "teste-local-2026");
await page.click("button:has-text('Entrar')");
await page.waitForTimeout(3500);
await page.screenshot({ path: `${OUT}/05-chat-bots-dark.png` });
await browser.close();
