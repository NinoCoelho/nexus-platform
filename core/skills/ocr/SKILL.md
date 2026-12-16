---
name: ocr
description: Extract text from scanned PDFs and images with Tesseract (word boxes, language packs, page ranges) when the `ocr_image` tool is not enough; use for "OCR this", "read this scan", non-selectable-text documents. Skip for a quick read of a vault image or scan (call `ocr_image` directly) and for PDFs with selectable text (use markitdown).
type: procedure
role: extraction
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use
- The user wants to extract text from a scanned PDF, image (PNG, JPEG, TIFF), or any document where text is not selectable.
- The user says "OCR this", "read this scanned document", "extract text from image", or similar.
- Prefer this over `page.extract_text()` (pdfplumber/pypdf) when the source is raster/scanned rather than vector text.

## Start with `ocr_image`

For an image or scanned PDF that is already in the vault, call the `ocr_image` tool first: it returns layout-preserving Markdown and caches the result. Use the Tesseract recipes below only when you need word boxes/confidence, a specific language pack, page slicing, or the tool is unavailable. The `terminal` sandbox cannot see the vault: bring the file with `workspace_transfer` (`direction: "to_workspace"`, `vault_path`, `workspace_path: "/workspace/<file>"`) and run the scripts on `/workspace/<file>`. Report the extracted text in chat; if it must be kept, save it with `vault_write` (or `workspace_transfer` `to_vault`).

## Prerequisites

This skill has an isolated Python environment managed by Nexus (provides `pytesseract`, `Pillow`, `pdf2image`, `numpy` and `rapidocr-onnxruntime`). After calling `skill_view(name="ocr")`, use the `python.path` from the response (referred to as `$SKILL_PYTHON` below).

```bash
command -v tesseract >/dev/null || { echo "missing: tesseract — install with: brew install tesseract (macOS) | apt-get install tesseract-ocr (Debian/Ubuntu)"; exit 1; }
command -v pdftoppm >/dev/null || { echo "missing: pdftoppm (needed for PDFs) -- install with: brew install poppler (macOS) | apt-get install poppler-utils"; exit 1; }
```

For non-English OCR, additional language packs are needed:

```bash
brew install tesseract-lang             # macOS — all languages
sudo apt-get install tesseract-ocr-por  # Debian/Ubuntu — single language (Portuguese here)
```

On Windows, point `pytesseract` at the binary explicitly: `pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"`.

## Steps

### 1. OCR a single image

```python
import pytesseract
from PIL import Image

img = Image.open("document.png")
text = pytesseract.image_to_string(img)
print(text)
```

### 2. OCR a scanned PDF (page-by-page)

```python
import pytesseract
from pdf2image import convert_from_path

images = convert_from_path("scanned.pdf")
full_text = ""
for i, image in enumerate(images):
    full_text += f"--- Page {i+1} ---\n"
    full_text += pytesseract.image_to_string(image)
    full_text += "\n\n"
print(full_text)
```

### 3. OCR with language selection

```python
text = pytesseract.image_to_string(img, lang="eng+por")
```

### 4. OCR with bounding-box data (structured extraction)

```python
data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
for i, word in enumerate(data["text"]):
    if word.strip():
        print(f"Word: {word}  |  Conf: {data['conf'][i]}  |  Pos: ({data['left'][i]}, {data['top'][i]})")
```

### 5. OCR a slice of pages

```python
images = convert_from_path("scanned.pdf", first_page=1, last_page=5)
```

## Gotchas
- **Resolution matters.** `pdf2image` defaults to 200 DPI. For poor scans, bump to 300–400: `convert_from_path("file.pdf", dpi=300)`. Higher DPI = better OCR but slower and more memory.
- **Large PDFs** — `convert_from_path` loads all pages into memory at once. For 50+ pages, batch via `first_page`/`last_page`.
- **Mixed content** — if a PDF has both selectable text and scanned pages, use `pdfplumber` first to check `page.extract_text()`; fall back to OCR only on pages with no/minimal text.
- **Tables in scanned docs** — Tesseract alone handles tables poorly. For structured tables use `img2table` or `camelot`.
