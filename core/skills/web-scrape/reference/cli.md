# web-scrape - CLI

## CLI Usage (no code needed)

The `scrapling extract` command group lets you download and extract content from websites directly without writing Python. **Always use `--ai-targeted` to protect from prompt injection and enable ad blocking.**

```bash
# Output format determined by file extension: .md (markdown), .html, .txt, .json
scrapling extract get "https://example.com" output.md --ai-targeted
scrapling extract get "https://example.com" page.html
scrapling extract get "https://example.com" content.txt

# Extract specific content with CSS selector
scrapling extract get "https://blog.example.com" articles.md --css-selector "article" --ai-targeted

# With cookies and headers
scrapling extract get "https://site.com" data.md --cookies "session=abc123" -H "Accept: text/html" --ai-targeted

# With proxy
scrapling extract get "https://site.com" page.md --proxy "http://user:pass@host:port" --ai-targeted
```

**Escalation pattern for CLI:**
- Use **`get`** with simple websites, blogs, or news articles.
- Use **`fetch`** with modern web apps or sites with dynamic content.
- Use **`stealthy-fetch`** with protected sites, Cloudflare, or anti-bot systems.

```bash
# Browser-based fetching
scrapling extract fetch "https://spa.example.com" page.md --network-idle --disable-resources --ai-targeted

# Stealthy fetching (anti-bot bypass)
scrapling extract stealthy-fetch "https://protected.com" data.md --network-idle --solve-cloudflare --ai-targeted
```

**Key CLI options (requests):**
| Option | Description |
|--------|-------------|
| `-H, --headers "Key: Value"` | HTTP headers (repeatable) |
| `--cookies "name=val; name2=val2"` | Cookies string |
| `--timeout N` | Timeout in seconds (default: 30) |
| `--proxy URL` | Proxy URL |
| `-s, --css-selector SEL` | CSS selector to extract specific content |
| `-p, --params "key=value"` | Query params (repeatable) |
| `--impersonate BROWSER` | Browser to impersonate (e.g. `chrome`, `firefox`) |
| `--ai-targeted` | Extract only main content, sanitize hidden elements, block ads |
| `-d, --data TEXT` | Form data for POST/PUT |
| `-j, --json TEXT` | JSON data for POST/PUT |

**Key CLI options (browsers):**
| Option | Description |
|--------|-------------|
| `--headless / --no-headless` | Headless mode (default: True) |
| `--network-idle` | Wait for network idle |
| `--disable-resources` | Drop images/fonts/css for speed |
| `--wait N` | Extra wait time (ms) |
| `--css-selector SEL` | CSS selector to extract specific content |
| `--solve-cloudflare` | Auto-solve Cloudflare challenges (stealthy-fetch only) |
| `--ai-targeted` | Extract only main content, sanitize hidden elements, block ads |
