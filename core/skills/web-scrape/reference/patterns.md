# web-scrape - common patterns

## Common Patterns

### Scrape a list of items
```python
from scrapling.fetchers import Fetcher

page = Fetcher.get('https://books.toscrape.com/')
books = []
for book in page.css('article.product_pod'):
    books.append({
        'title': book.css('h3 a::attr(title)').get(),
        'price': book.css('.price_color::text').get(),
        'rating': book.css('p.star-rating').attrib.get('class', '').replace('star-rating ', ''),
    })
```

### Handle pagination
```python
from scrapling.fetchers import Fetcher

url = 'https://example.com/page/1'
all_items = []
while url:
    page = Fetcher.get(url)
    for item in page.css('.item'):
        all_items.append(item.css('h2::text').get())
    next_link = page.css('a.next::attr(href)').get()
    url = page.urljoin(next_link) if next_link else None
```

### Bypass Cloudflare-protected page
```python
from scrapling.fetchers import StealthyFetcher

page = StealthyFetcher.fetch(
    'https://protected-site.com',
    headless=True,
    network_idle=True,
    solve_cloudflare=True,
    wait=2000,
)
data = page.css('.content::text').get()
```

### Automate interactions (click, scroll, etc.)
```python
from scrapling import PlayWrightFetcher

async def scroll_and_accept(page):
    await page.click('#accept-cookies')
    await page.evaluate('window.scrollTo(0, document.body.scrollHeight)')
    await page.wait_for_timeout(2000)

result = PlayWrightFetcher.fetch(
    'https://example.com',
    headless=True,
    page_action=scroll_and_accept,
    wait=1000,
)
```

### Scrape with authenticated session (cookies)
```python
from scrapling import StealthyFetcher

# Cookies exported via the Nexus Chrome extension live at ~/.nexus-platform/cookies/
# as Netscape-format files named <domain>.cookies.txt — parse them directly.
import os
cookie_dir = os.path.expanduser('~/.nexus-platform/cookies/')
cookie_file = os.path.join(cookie_dir, 'www.example.com.cookies.txt')

cookie_pairs = []
if os.path.exists(cookie_file):
    with open(cookie_file) as f:
        for line in f:
            if line.startswith('#') or not line.strip():
                continue
            parts = line.strip().split('\t')
            if len(parts) >= 7:
                name = parts[5].strip()
                value = parts[6].strip().strip('"')
                cookie_pairs.append(f"{name}={value}")

# Fallback: also check for dot-prefixed domain names
if not cookie_pairs:
    alt = os.path.join(cookie_dir, '.www.example.com.cookies.txt')
    if os.path.exists(alt):
        with open(alt) as f:
            for line in f:
                if line.startswith('#') or not line.strip():
                    continue
                parts = line.strip().split('\t')
                if len(parts) >= 7:
                    name = parts[5].strip()
                    value = parts[6].strip().strip('"')
                    cookie_pairs.append(f"{name}={value}")

cookie_header = "; ".join(cookie_pairs)

page = StealthyFetcher.fetch(
    'https://www.example.com/feed/',
    headless=True,
    network_idle=True,
    extra_headers={'Cookie': cookie_header},
    timeout=30000,
)
```

> **Tip:** cookie jars are imported through the platform (`POST /cookies/import`, from the Nexus Chrome extension) into `~/.nexus-platform/cookies/` on the server. If no jar exists for the domain, ask the user to export their login first.
