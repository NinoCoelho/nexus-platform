# web-scrape - fetchers, parsing, selectors

### 1. Fetch the page

**Static HTTP (fastest):**
```python
from scrapling import Fetcher

# GET
page = Fetcher.get('https://example.com')

# POST with data
page = Fetcher.post('https://example.com/api', json={'key': 'value'})

# With proxy
page = Fetcher.get('https://example.com', proxy='http://user:pass@host:port')
```

**Dynamic (JS rendering via Playwright):**
```python
from scrapling import PlayWrightFetcher

page = PlayWrightFetcher.fetch('https://example.com', headless=True, network_idle=True)
```

**Stealthy (bypass Cloudflare etc.):**
```python
from scrapling import StealthyFetcher

page = StealthyFetcher.fetch(
    'https://example.com',
    headless=True,
    network_idle=True,
    block_webrtc=True,
    extra_headers={'Cookie': 'session=abc123'},  # For authenticated sessions
)
```

**Key shared fetcher options:**
| Option | Description | Default |
|--------|-------------|---------|
| `headless` | Run browser hidden | `True` |
| `network_idle` | Wait until no network activity (500ms) | `False` |
| `wait` | Extra wait time after load (ms) | `0` |
| `timeout` | Timeout for all operations (ms) | `30000` |
| `extra_headers` | Dict of headers (includes Cookie, User-Agent, etc.) | — |
| `proxy` | Proxy string or dict `{server, username, password}` | — |
| `block_images` | Block images | `False` |
| `block_webrtc` | Block WebRTC (fingerprinting) | `False` |
| `disable_resources` | Drop images/fonts/css for speed | `False` |
| `page_action` | Async function(page) for post-load automation | — |
| `wait_selector` | CSS selector to wait for | — |
| `wait_selector_state` | State for wait_selector (`attached`, `visible`, etc.) | `attached` |

### 2. Parse the response

The returned `page` is a `Response` object (extends `Selector`). Key properties:

```python
page.status           # HTTP status code
page.headers          # Response headers dict
page.cookies          # Response cookies dict
page.body             # Raw response body (bytes)
page.text             # Text content
page.json()           # Parse body as JSON
```

### 3. Select elements

**CSS selectors:**
```python
# Get all matching elements (returns list-like Selectors)
products = page.css('.product')

# Get first match by index
first = page.css('.product')[0]

# Extract text
title = page.css('h1::text').get()          # first match text
titles = page.css('h1::text').getall()       # all match texts

# Extract attributes
href = page.css('a::attr(href)').get()
src = page.css('img::attr(src)').getall()

# Chain/nest selectors
product = page.css('.product')[0]
price = product.css('.price::text').get()
```

**XPath selectors:**
```python
products = page.xpath('//div[@class="product"]')
title = page.xpath('//h1/text()').get()
href = page.xpath('//a/@href').get()
```

**Find by text/regex:**
```python
# Exact text match
el = page.find_by_text('Tipping the Velvet')

# Partial text match
els = page.find_by_text('Velvet', partial=True)

# Regex match
import re
els = page.find_by_regex(re.compile(r'product\s+\d+'), case_sensitive=False)
```

**Filter-based searching (find/find_all):**
```python
article = page.find('article')
articles = page.find_all('article')
```

### 4. Work with elements

Each element is a `Selector` with these properties/methods:

```python
el.text               # Direct text content
el.get_all_text()     # All nested text recursively
el.tag                # Tag name (e.g. 'div')
el.attrib             # Attributes dict
el['class']           # Access attribute directly
el.html_content       # Inner HTML string
el.prettify()         # Pretty-printed HTML
el.parent             # Parent element
el.children           # Direct child elements
el.path               # List of ancestors (root → parent)
el.find_similar()     # Find structurally similar elements on the page
el.has_class('foo')   # Check if element has class
el.css(...)           # Search within this element
el.xpath(...)         # Search within this element
```

### 5. Find similar elements (adaptive feature)

```python
one_product = page.css('.product')[0]
all_products = one_product.find_similar(
    similarity_threshold=0.2,
    ignore_attributes=('href','src'),
)
```

### 6. Export / save results

Write extracted data to the vault or return structured results:

```python
data = []
for product in page.css('.product'):
    data.append({
        'title': product.css('h3::text').get(),
        'price': product.css('.price::text').get(),
        'url': product.css('a::attr(href)').get(),
    })
```

Then save with `vault_write` to `research/` or `notes/`.
