// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import { chromium } from "playwright-core";
const browser = await chromium.launch({ headless: true, channel: "chrome" });
const page = await browser.newPage({ viewport: { width: 1280, height: 800 } });
await page.goto("http://127.0.0.1:18900/", { waitUntil: "networkidle", timeout: 20000 });
await page.waitForTimeout(600);
await page.screenshot({ path: "/tmp/shot-login2.png" });
await browser.close();
