# Precision Studio — UI/UX Design Specification

Version 1.0 | Implementation baseline | AI workspace / desktop-first responsive web application

## 1. Direction
Combine Precision (65%, Linear/Raycast), Editorial (25%, Notion/Craft), and Studio (10%, Arc). These percentages describe design influence, not measurable screen area. Prioritize functionality, content, keyboard navigation, progressive disclosure, restrained personality, consistency and accessibility. This is a proposed original system, not an official specification of the reference products.

## 2. Semantic color tokens
Use CSS custom properties and semantic tokens rather than hard-coded component colors. Default to system theme; allow explicit light/dark override and persist it. Warm paper surfaces belong primarily to reading/editor contexts.

| Token | Light | Dark |
|---|---|---|
| background | #FAFAFA | #111113 |
| sidebar | #F4F4F5 | #18181B |
| surface | #FFFFFF | #1C1C20 |
| elevated | #FFFFFF | #242428 |
| hover | #EFEFF1 | #27272C |
| selected | #EDE9FE | #302747 |
| border | #E4E4E7 | #303036 |
| text | #18181B | #FAFAFA |
| text-secondary | #52525B | #A1A1AA |
| text-muted | #71717A | #A1A1AA |
| accent | #6D4ACB | #A78BFA |
| primary-fill | #6D4ACB | #7554D0 |
| primary-text | #FFFFFF | #FFFFFF |
| focus | #6D4ACB | #A78BFA |
| editorial-bg | #FCFAF6 | #191817 |
| editorial-text | #35322C | #E7E1D8 |
| success | #166534 | #86EFAC |
| warning | #92400E | #FCD34D |
| danger | #B91C1C | #FCA5A5 |
| info | #1D4ED8 | #93C5FD |

Status colors are for meaning, not decoration. Pair status color with text/icon. Use accent for primary action, selection and focus; avoid purple-tinted surfaces everywhere. Verify WCAG contrast in actual combinations, including hover/disabled states. No blanket gradients; optional primary-button gradient on onboarding only (#7654D1 to #6341BD).

## 3. Typography
UI: Inter or Geist, fallback system-ui. Editorial titles: Newsreader or Source Serif 4, optional. Code: JetBrains Mono, fallback monospace. Use tabular numerals for metrics. Avoid all-caps except short metadata labels.

| Role | Size / line height | Weight |
|---|---|---|
| Caption | 12/16px | 400–500 |
| Compact UI | 13/18px | 400–500 |
| Body UI | 14/20px | 400 |
| Button | 13/18px | 500 |
| Section | 16/24px | 600 |
| Page title | 24/32px | 600 |
| Editorial title | 32/40px | 500–600 |
| Reading body | 16/26px | 400 |

## 4. Geometry and spacing
4px base grid; tokens 4, 8, 12, 16, 20, 24, 32, 40, 48, 64px. Radius: controls 6px, menus 8px, cards 10px, dialogs 12px, pills only for compact statuses. Borders 1px. Shadows: level 1 `0 1px 2px rgb(0 0 0 / .06)`; level 2 `0 8px 24px rgb(0 0 0 / .12)`; adjust opacity in dark mode. No shadow on every panel. Icons: Lucide, 16px compact / 20px standard, stroke 1.75px. Touch targets >=44px where touch is primary.

## 5. Application shell
Desktop: 240px resizable sidebar (200–320px), collapsed 56px; 48px top bar; flexible main content; optional 320–400px inspector. Main padding 24px; reading column max 760px. Sidebar includes workspace switcher, search, primary navigation, contextual sections and settings/profile. Persist sidebar state. At <1024px collapse inspector into overlay; at <768px use drawer navigation and single-column content. Avoid horizontal overflow except intentional tables/code.

## 6. Components
- Buttons: primary filled, secondary outlined, ghost, destructive; 32px compact, 36px default, 44px touch. One dominant action per region. Loading retains width.
- Inputs: 36px, 1px border, visible label, helper/error text; focus ring 2px with offset. Never placeholder-only labels.
- Tables: 36px compact / 44px comfortable rows, sticky headers where appropriate, hairline separators, hover and selection, sortable columns, right-aligned numbers. Bulk actions appear on selection.
- Cards: 10px radius, 16px padding; reserve for genuinely grouped content. Interactive cards may lift 1px on hover; static cards do not.
- Menus/popovers: 8px radius, 4px internal padding, 32px items, level-2 shadow, keyboard navigation.
- Dialogs: 12px radius, 24px padding, focus trap, restore focus, Escape where safe. Confirm irreversible actions.
- Tabs: underline or quiet segmented treatment; avoid nested competing tab bars.
- Toasts: non-blocking feedback; persistent inline errors for critical failures.
- States: default, hover, active, focus-visible, selected, disabled, loading, empty, error, offline, partial success. Preserve existing content during refresh when safe.

## 7. Motion
150ms standard, 100ms hover, 200ms overlays; ease-out `cubic-bezier(.2,.8,.2,1)`. Animate opacity/transform rather than layout where possible. No bounce or decorative loops. Respect prefers-reduced-motion; remove nonessential motion. Do not delay functional feedback.

## 8. Screen-specific application
| Screen | Dominant language | Treatment |
|---|---|---|
| Agent list | Precision | Dense sortable list, health and execution status |
| Agent detail | Precision | Configuration, tools, runs, logs, inspector |
| Execution monitor | Precision | Streaming logs, timestamps, filters, pause auto-scroll |
| Knowledge base | Editorial | Reading column, hierarchy, source citations |
| AI conversation | Editorial + Precision | Readable responses, compact controls, expandable tool details |
| GraphRAG explorer | Precision | Graph canvas, search, filters, selected-node inspector, accessible list alternative |
| Workspace home | Studio + Precision | Restrained cards, clear actions, useful recent activity |
| Onboarding | Studio | Warm welcome, subtle accent, guided steps |

Agent statuses: idle, queued, running, awaiting input, succeeded, failed, cancelled. Show label plus icon, not color alone. Distinguish model-generated output from source evidence. Show timestamps and provenance when available. Never imply success before confirmation.

## 9. Keyboard and accessibility
Cmd/Ctrl+K opens command palette; Escape dismisses topmost safe overlay; Cmd/Ctrl+Enter submits where explicitly indicated; avoid overriding browser/OS shortcuts. Show shortcuts next to actions. Support logical tab order, visible focus, semantic HTML, screen-reader labels, live regions for meaningful updates, and keyboard alternatives for drag/drop. Target WCAG 2.2 AA (4.5:1 normal text, 3:1 large text and relevant UI boundaries). Test at 200% zoom, reduced motion, both themes and narrow screens. Do not claim compliance until tested.

## 10. Implementation contract
Framework-neutral; React/TypeScript, Tailwind and accessible headless primitives are optional recommendations. Organize tokens into primitive, semantic and component layers. Build shared primitives before screen-specific components. Use theme-aware syntax highlighting. Prefer CSS variables for themes. Maintain component examples (e.g. Storybook) for all states. No screen-specific overrides without documented rationale.

```css
:root {
  --bg: #fafafa; --surface: #fff; --sidebar: #f4f4f5;
  --fg: #18181b; --muted: #71717a; --border: #e4e4e7;
  --accent: #6d4acb; --primary: #6d4acb; --on-primary: #fff;
  --radius-control: 6px; --radius-card: 10px; --radius-dialog: 12px;
  --motion-fast: 100ms; --motion-normal: 150ms; --motion-overlay: 200ms;
  --ease-out: cubic-bezier(.2,.8,.2,1);
  --font-ui: Inter, system-ui, sans-serif;
}
[data-theme="dark"] {
  --bg: #111113; --surface: #1c1c20; --sidebar: #18181b;
  --fg: #fafafa; --muted: #a1a1aa; --border: #303036;
  --accent: #a78bfa; --primary: #7554d0;
}
@media (prefers-reduced-motion: reduce) {
  :root { --motion-fast: 0ms; --motion-normal: 0ms; --motion-overlay: 0ms; }
}
```

## 11. Anti-patterns
Avoid gradients on every card, excessive glassmorphism, neon glow, oversized headings in operational views, decorative charts, redundant cards, nested rounded containers, excessive badges, icon-only ambiguous actions, hidden keyboard focus, and generic AI sparkle decoration. Avoid using accent as a substitute for hierarchy.

## 12. Acceptance criteria
- Both themes use semantic tokens consistently; no unexplained hard-coded colors.
- Operational screens remain compact and usable with realistic long labels and large datasets.
- Reading screens use comfortable line length and typography.
- Primary actions are obvious; keyboard navigation and focus restoration work.
- All components expose applicable interaction and failure states.
- Responsive shell works at 375, 768, 1024 and 1440px widths.
- Contrast, reduced motion and keyboard behavior are verified; visual regression checks cover both themes.
- No unnecessary motion, decoration or layout shifts during loading.

## 13. Assumptions and open decisions
Desktop-first AI workspace is an assumed target, not a confirmed product requirement. Purple accent, typefaces, density, dimensions, breakpoints and stack suggestions are proposed defaults. Brand identity, exact information architecture, localization, mobile requirements and actual implementation accessibility remain to be validated. No existing codebase was inspected and no implementation or compliance testing was performed.
