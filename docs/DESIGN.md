# Cairn design system

A short guide for everyone who builds a page. The goal is a calm tool: neutral surfaces, one accent
color, meaning colors only where they mean something. The tokens live in `web/src/index.css`; the
shared components live in `web/src/components/`. `make check` enforces the hard rules (see the end).

## Type

| Name | Size / line height | Weight | Use | Class |
|---|---|---|---|---|
| Title | 24 / 32 | 600 | page title (one per page, `h1`) | `text-title` (PageHeader uses `text-xl sm:text-2xl`) |
| Section | 16 / 24 | 600 | section and card titles (`h2`) | `text-section` |
| Body | 14 / 22 | 400 | normal UI text | `text-body` or `text-sm` |
| Meta | 12 / 16 | 400-500 | dates, counts, labels, badges | `text-meta` (same as `text-xs`) |
| Prose | 16 / 28 | 400 | documents only (DocumentView) | `text-prose` |

- **Nothing below 12 px.** Do not write `text-[10px]`, `text-[11px]`, `text-[12.5px]` or
  `text-[13px]`; use `text-meta`.
- Headings follow the page outline: one `h1` (the page title), then `h2` for cards and sections.
  `Card` and `EmptyState` render their titles as `h2`.

## Spacing

A 4 px grid.

- Page padding 24 px (16 px on phones).
- Card padding 16 px (20 px for large cards).
- List rows 44 px (one line) or 56 px (two lines). Sidebar rows 32 px.

## Radius

- 6 px (`rounded-control`): inputs, buttons, chips, badges.
- 10 px (`rounded-card`): cards, popovers, menus, modals.
- Full (`rounded-full`): only avatars and dots.

## Color

- Neutrals for about 95% of the screen: `bg-bg`, `bg-surface`, `bg-subtle`, `text-fg`,
  `text-muted`, `border-line`, `border-line-strong`.
- **Teal (accent) only for**: the primary button, the active nav item, links and the focus ring.
- **Meaning colors only for meaning**: `ok` (done, good), `warn` (needs attention), `danger`
  (broken, failed, destructive), `info` (open, in progress). Never as decoration.
- Stages and tags are neutral (a small colored dot is fine).
- At most **one primary button per view** and **two colored badges per card**.
- Never use raw Tailwind palette classes (`amber-`, `sky-`, `pink-`, `emerald-`, …). Add a token in
  `index.css` instead. Brainstorm notes use `note-card note-<color>` (and `note-swatch note-<color>`
  for the small color dot): a colored card in light mode, a soft background with a 3 px colored left
  border in dark mode.
- Dark mode has its own values for every token (`.dark` in `index.css`). Muted text is `#aaa59e` in
  dark mode so small text keeps at least 4.5:1 contrast.

## Badges: one API

| Component | Looks like | Use for |
|---|---|---|
| `StatusBadge` | dot in the meaning color + the word | status values (open, done, failed, checked, …) |
| `StageBadge` | neutral chip with a 6 px colored dot | lifecycle stage of a step or run |
| `Tag` | neutral chip | tags, kinds, roles people choose |
| `TypeLabel` | neutral 12 px small caps | "what kind of thing": RESULT, DATASET |
| `Badge` | filled chip in a tone | counts and rare highlights only |

`statusTone(status)` gives the meaning color of a status if you need it elsewhere (for a dot in a
list, for example). `typeLabel(type)` gives the name people see for an entity type (finding ->
"Result", thread -> "Discussion", pointer -> "Data file", …). Use it wherever a type is shown.

## Buttons

- Variants: `primary` (one per view), `secondary` (default), `ghost` (quiet actions in toolbars),
  `danger` (destructive, in confirm dialogs).
- Sizes: `md` in page headers and forms, `sm` in toolbars and cards.
- Disabled: normal colors, 50% opacity, a "not allowed" cursor, no hover change. Say why in a
  `title` when the reason is not obvious.

## Layout rules (SPEC-V2 U)

- (Full mode) Right side columns can collapse to a thin bar: `SideColumnLayout` (entity pages, Home) and the
  comment margin of `DocumentView` (the bar shows the comment count). The state is remembered per
  browser with `useCollapsed(COLLAPSE_KEYS.…)` from `components/collapse.ts`.
- One obvious way to each destination: no page-header button that repeats a sidebar item.

## Cairn Lite (the default mode)

"Cairn Lite" is the simple mode and is on by default; "Full Cairn" shows every part. Only the UI
changes between the two: API, agent (MCP) tools, Markdown files and data are the same. **Full mode
stays as it is**: a Lite change must not change what Full shows. The switch is `useLite()` from
`layout/lite.ts` (`[lite, setLite]`, remembered per browser); the same control
(`layout/LiteSwitch.tsx`) sits in the sidebar footer, the avatar menu and Account settings › View,
in both modes, so it never moves or vanishes when you click it.

Why these rules (the practice of Linear, Notion, Google Docs and Basecamp):
- **Few choices.** Every extra row or button makes each choice slower (Hick's law). Lite keeps
  only what a team uses every week; the rest is one switch or one URL away.
- **One obvious action per page.** One primary button tells people what the page is for. Other
  actions wait in one "…" menu.
- **Progressive disclosure.** Show the few things most people need; put the rest one click away
  ("Details", "Show", the "…" menu). Nothing is removed, only hidden until asked for.
- **The text is the page.** Notes sit next to the text they are about, like comments in Google
  Docs, not in a thread at the bottom that people must scroll to and match by hand.
- **Calm look.** White space and type do the grouping, not boxes and borders. One accent color.

### The 8 rows and the top bar

- Sidebar: `LITE_NAV` in `layout/nav.ts`: Home, Ideas, Tasks, Meetings, Decisions, Data,
  Experiments, Docs. Flat rows, no group titles, no tabs. A row stays active on the hidden pages
  it holds (`also`; for example Ideas holds Discussions and Boards, Data holds Issues). Footer:
  the Settings and Agents icons and the "Cairn Lite" switch. Hidden parts (Story, Map, Numbers,
  Boards, Discussions, Literature, Submissions, Presentations, Code, Log, Live, Stages, This week)
  stay reachable by URL and in Full. Do not add a ninth row; put a new part under an existing row
  (`also`) or in Full only.
- Top bar: logo, project switcher, Search, "+ New", the bell, the avatar. "How Cairn works", the
  theme and the Lite switch are in the avatar menu.
- Create: one "+ New" menu (Idea, Task, Meeting notes, Decision, Dataset, Doc).
  `openNewItem(kind)` from `layout/newItem.ts` opens a create form from anywhere in a project
  (`layout/NewItemHost.tsx` shows it). List pages use the same words ("New decision").

### List pages

- The parts in `layout/LiteParts.tsx` (`LiteSection`, `LiteList`, `LiteRow`, `QuietStatus`,
  `Segmented`, `LiteSearch`). One primary action per page; the rest in a "…" menu. No filter bar:
  a search box and at most one small segmented choice.
- Status is a colored dot plus a word, not a filled badge, with the same human word everywhere
  (`liteStatusLabel`: "To do", "New", "Accepted"; `StatusBadge` and `QuietStatus` use it in Lite).
- Tasks: three lanes (To do / Doing / Done; backlog shows in To do, review in Doing), one "Add a
  task" per lane, drag handle and "…" only on hover (always on touch screens), one list on phones.
- Empty states: one short sentence and the one action that fills the page.

### Item pages

`EntityPageShell` picks the Lite layout itself (`LiteShell`). A Lite item page has:

- **Header**: breadcrumb (it starts at the Lite sidebar row), title, status, ONE meta line
  (author, date).
- **One main action** on the right, from `liteActions` (usually Edit).
- **One "…" menu** next to it: the page's own items first (`liteMoreItems`: actions that are
  buttons in Full), then Follow, Share, Add to presentation, Create a GitHub issue, Attachments,
  Links and backlinks, Open file, and last the destructive items.
- **Properties**: give the shell `properties`; mark the 3-5 most useful rows `inline` (they show
  under the title). The rest, and every empty property, go into a closed **Details** disclosure.
  Dates show as text ("18 Nov 2026") and become a field on click.
- **No** side column, reactions row, "Discussions about this" box, comment thread at the bottom,
  or in-page tabs. Secondary parts (a reproduce checklist, a run's metrics table) open on demand
  with a quiet "Show". Story chapters and stages are not shown in Lite.

### Notes in the margin

- Show the main text with `DocumentView` and pass `lite={lite}`. Select text and press "Add a
  note" for a note on that passage; the "Add a note" button in the margin header adds a note on
  the whole page. In Lite the word is "note"; in Full it is "comment". They are the same thing.
- A page with several text fields (decision, idea, step, issue, run, dataset) uses ONE view with
  `sections` (one entry per field: `field`, `title`, `markdown`, `onEdit`): one margin, one notes
  header, one "Add a note", and on phones all notes once at the end, like one Google Doc. (Full
  still shows one view per field on some pages; see docs/ROADMAP.md.)
- One view per page lists the page notes (`pageNotes`, default on in Lite). It also lists notes
  on a field that no view on screen shows. If no view lists the page notes (no main text, or the
  edit form is open), the shell shows them in a small "Notes" list (`docview/EntityNotes.tsx`).
  Rule: **no existing comment may disappear** when a page moves to Lite.
- Narrow screens (by container width, not window width): the notes go below the text, not into a
  bottom sheet.
- Suggested edits can be accepted only on types whose text the backend can change
  (`SUGGEST_TYPES` in `DocumentView.tsx`); tasks, datasets, runs and steps take notes only.

### Look

- Fewer boxes: white space and headings group things, not cards inside cards. Lists are
  `LiteList` rows with thin dividers; properties use `PropertiesPanel variant="list"` (no box).
- One accent color (teal) for the primary button, the active row, links and focus. Meaning
  colors only for meaning; at most one colored status per row.
- Keep the type scale, tokens and accessibility rules below. Every icon-only control in Lite
  (drag handle, "…", the rail switch) keeps its `aria-label` and a visible focus ring.

## Accessibility

- Dialogs: use `Modal` (or `useFocusTrap` from `components/focusTrap.ts` for a custom overlay).
  Tab stays inside, Escape closes, the first field gets the focus, focus goes back on close, the
  dialog is named by its title.
- Every icon-only button has an `aria-label`. Decorative icons get `aria-hidden`.
- `aria-label` only on elements with a role (`button`, `nav`, `aside`, `role="group"`, `role="img"`, …).
  For a plain element, use visible text or `sr-only` text.
- Inline links inside running text are underlined (done in `index.css` for prose and for
  `text-accent` links in paragraphs). A link inside a list row next to other text gets
  `underline` itself.
- A `<pre>` block that can scroll sideways gets `tabIndex={0}`, `role="region"` and an
  `aria-label`, so the keyboard can reach it.
- Text on a colored cell (heat maps) picks its color from the cell: `text-accent-fg` on dark
  cells, `text-fg` on light ones. Do not dim small counts with `opacity`.
- Placeholders use `text-muted` (no lighter shade). Avatars use background lightness 0.50 so white
  initials keep 4.5:1.
- Reduced motion: `index.css` turns off CSS animations and smooth scrolling when the system asks
  for less motion. For motion made in JavaScript use `prefersReducedMotion()` or
  `scrollBehavior()` from `components/motion.ts` (scrollIntoView, React Flow `setCenter`,
  animated edges).

## Performance

- Read views must not load the editors or the big renderers up front. CodeMirror loads with
  `import()` (`LazyMarkdownEditor`, the lazy `LiveEditor` in DocumentView, the lazy `DocEditor` in
  DocPage); KaTeX and highlight.js load only when a text has math or a fenced code block with a
  language (`Markdown.tsx`); Mermaid loads only for a diagram.
- Budget: the doc read view adds at most 450 KB of raw JavaScript on top of the app shell
  (`node web/scripts/check-bundle.mjs` after a build; also fails if CodeMirror, KaTeX or Mermaid is
  in the static imports of the route).

## What `make check` enforces

- No `text-[10px]` or `text-[11px]` anywhere in `web/src` (also checked by
  `tests/test_design_system.py` in `make test`), and no other font sizes below 12 px.
- No raw `amber-`, `sky-`, `pink-`, `emerald-` color classes outside `index.css`.
- The JS budget of the doc read view (`web/scripts/check-bundle.mjs`).
