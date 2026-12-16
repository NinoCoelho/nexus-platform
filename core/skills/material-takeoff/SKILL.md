---
name: material-takeoff
description: Parse CAD/BIM/PDF files (IFC, DXF, DWG, Bluebeam PDF, raw blueprint PDF, CSV) into a structured material takeoff table counting doors, windows, outlets and other building components; use for "material takeoff", "quantity survey", "count the windows/doors/outlets", "bill of materials from this drawing". Skip for plain spreadsheets that need no drawing parsing (use scripting-plan / vault_csv).
type: procedure
role: extraction
platform: nexus
platform_version: "0.1"
nexus_status: stable
runs_on: any
nexus_authored_by: builtin
---

## When to use
- User has a construction/architectural drawing file and wants to count materials (doors, windows, outlets, fixtures, etc.)
- User says "count the windows/doors/outlets", "material takeoff", "quantity survey", "bill of materials from this drawing"
- Input can be .ifc, .dxf, .dwg, .pdf (Bluebeam or raw), .csv, .xlsx
- Prefer over manual counting or manual spreadsheet entry for any construction takeoff

## Steps

### 1. Detect file format and route

Check the file extension and probe the file:

```
.ifc  → IFC parser (ifcopenshell)
.dxf  → DXF parser (ezdxf)
.dwg  → Try ezdxf first. If it fails → QCAD dwg2svg → SVG geometry parser (see Step 3b)
.pdf  → Probe for annotations (pymupdf):
        - Has Bluebeam markups → Bluebeam PDF parser
        - No annotations → Raw blueprint OCR parser
.csv  → Direct CSV import
.xlsx → Convert to CSV or read via openpyxl, then import
```

### 2. Dependencies

This skill has an isolated Python environment managed by Nexus. After calling `skill_view(name="material-takeoff")`, use the `python.path` from the response (`$SKILL_PYTHON`) to run scripts that import `ifcopenshell`, `ezdxf`, `pymupdf`, or `openpyxl`.

The `terminal` usually runs in the server sandbox, which cannot see the vault: copy the drawing with `workspace_transfer` (`direction: "to_workspace"`, `vault_path`, `workspace_path: "/workspace/<file>"`) and parse `/workspace/<file>`. The takeoff table itself is delivered through `datatable_manage` (Step 5), which writes to the vault directly; if you also produce a file (e.g. xlsx/csv export), deliver it with `workspace_transfer` (`direction: "to_vault"`) and cite the returned `link`. If `executed_on` shows the user's own computer, files are already on their disk. Never build bridges with `http_call`.

Preflight (only the engines the format needs):

```bash
command -v dwg2svg >/dev/null || ls /opt/qcad*/dwg2svg /Applications/QCAD.app/Contents/MacOS/dwg2svg >/dev/null 2>&1 || echo "optional (DWG fallback only): dwg2svg missing -- brew install --cask qcad (macOS)"
```

For DWG files that ezdxf can't read, install QCAD:
```bash
# macOS
brew install --cask qcad

# Linux — download trial from https://www.ribbonsoft.com/en/qcad-downloads
# Then: chmod +x qcad*.run && ./qcad*.run
# CLI tool at: /opt/qcad*/dwg2svg or similar
```

### 3. Parse based on format

Full code and format-specific gotchas live in [reference/parsers.md](reference/parsers.md) (read only the section for the detected format):

| Format | Section | Confidence |
|---|---|---|
| IFC | 3a (ifcopenshell, `IFC_CATEGORIES` map) | exact |
| DWG that ezdxf cannot read | 3b (QCAD `dwg2svg` -> SVG geometry; needs `viewBox` normalization) | approximate |
| DXF | 3c (ezdxf, count `INSERT` blocks) | exact for named blocks |
| Bluebeam PDF | 3d (pymupdf annotations) | exact |
| Raw blueprint PDF | 3e (`ocr_image` tool or pymupdf text) | approximate |
| CSV/Excel | 3f (`vault_csv` or pandas) | exact |


### 4. Normalize to common schema

Every parser outputs rows matching this schema:

| field       | type   | description                          |
|-------------|--------|--------------------------------------|
| item        | text   | Category (Door, Window, Outlet...)   |
| subtype     | text   | Specific model/type if available     |
| quantity    | number | Count                                |
| level       | text   | Floor/level/page                     |
| material    | text   | Material if specified                |
| dimensions  | text   | Size if available                    |
| notes       | text   | Any additional info                  |
| source_file | text   | Original file name                   |
| format      | text   | IFC/DXF/DWG-SVG/PDF-BLUEBEAM/PDF-RAW/CSV |
| confidence  | text   | exact / approximate / manual         |

### 5. Create vault data-table

Create at `takeoffs/<project-slug>.md` using `datatable_manage action=create_table` (path = that file) then `add_rows`.

### 6. Print summary report

- Total items counted, breakdown by category and level
- Confidence note: which rows are exact vs approximate
- Flag unmapped/unknown items
- Link to vault data-table

## Gotchas

- **DWG binary is the hardest format.** ezdxf supports some DWG versions but many fail (especially AC1027+). Reliable fallback: QCAD `dwg2svg` → SVG geometry parser (3b; SVG pitfalls are listed at the end of `reference/parsers.md` — read them before using it). Always try ezdxf first.
- **IFC type names vary by exporter.** Normalize via `IfcTypeObject`; fall back to class name. Some use `IfcBuildingElementProxy` for everything — keyword-match the `Name` field.
- **DXF block names are firm-specific.** No standard naming. List all blocks on first run, let user map categories. Cache the mapping.
- **Bluebeam annotations can be lost** if PDF was re-saved through non-Bluebeam tool. Check annotation count first; if zero, warn and fall back to OCR.
- **PDF OCR is approximate.** Flag every row. Never trust as final.
- **CSV column names vary wildly.** Use fuzzy matching; confirm with user if ambiguous.
- **Large IFC files (>50MB).** Warn user; consider filtering by floor/zone.
- **Confidence tracking is critical.** IFC/DXF = exact. Bluebeam markups = exact. SVG-derived = approximate. OCR = approximate. Always tag rows.
- **Multiple files per project.** Handle each separately, merge into one table with level breakdown.
