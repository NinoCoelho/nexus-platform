# web-scrape - sessions and spiders

## Persistent Sessions

Keep connections alive across multiple requests. Much more efficient for multi-page scraping.

**HTTP Session (reuses connection + TLS fingerprint):**
```python
from scrapling.fetchers import FetcherSession

all_quotes = []
with FetcherSession(impersonate="chrome") as session:
    for i in range(1, 11):
        page = session.get(f"https://quotes.toscrape.com/page/{i}/", stealthy_headers=True)
        quotes = page.css(".quote .text::text").getall()
        all_quotes.extend(quotes)
        print(f"Page {i}: {len(quotes)} quotes (status {page.status})")
```

**Dynamic Session (browser stays open across requests):**
```python
from scrapling import PlayWrightFetcher

with PlayWrightFetcher.Session(headless=True, disable_resources=True) as session:
    for i in range(1, 11):
        page = session.fetch(f"https://quotes.toscrape.com/page/{i}/")
        # page is a full Response object — use .css(), .xpath(), etc.
```

**Stealthy Session (persistent stealth browser):**
```python
from scrapling import StealthyFetcher

with StealthyFetcher.Session(headless=True) as session:
    for i in range(1, 11):
        page = session.fetch(f"https://protected-site.com/page/{i}/")
        # bypasses anti-bot on every request
```

---

## Spider Framework (concurrent crawling)

For full-site crawls with automatic pagination, concurrent requests, and export.

```python
from scrapling.spiders import Spider, Response

class QuotesSpider(Spider):
    name = "quotes"
    start_urls = ["https://quotes.toscrape.com/"]
    concurrent_requests = 5  # fetch up to 5 pages at once

    async def parse(self, response: Response):
        # Extract all quotes on the current page
        for quote in response.css(".quote"):
            yield {
                "text": quote.css(".text::text").get(),
                "author": quote.css(".author::text").get(),
                "tags": quote.css(".tags .tag::text").getall(),
            }

        # Follow pagination links automatically
        next_page = response.css(".next a")
        if next_page:
            yield response.follow(next_page[0].attrib["href"])

if __name__ == "__main__":
    result = QuotesSpider().start()
    print(f"Scraped: {result.stats.items_scraped} items")
    print(f"Requests: {result.stats.requests_count}")
    print(f"Time: {result.stats.elapsed_seconds:.2f}s")
    print(f"Speed: {result.stats.requests_per_second:.2f} req/s")

    # Export to JSON
    result.items.to_json("quotes.json", indent=True)
```

**Spider features:**
- `concurrent_requests` — parallel page fetching
- `response.follow(url)` — queue another URL for crawling
- `result.stats` — live crawl statistics (items_scraped, requests_count, elapsed_seconds, requests_per_second)
- `result.items` — all yielded items, with `.to_json()` export
- Pause/resume checkpoints for long-running crawls
- Automatic proxy rotation support
