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
  `index.css` instead.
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
"Result", thread -> "Question", pointer -> "Data file", …). Use it wherever a type is shown.

## Buttons

- Variants: `primary` (one per view), `secondary` (default), `ghost` (quiet actions in toolbars),
  `danger` (destructive, in confirm dialogs).
- Sizes: `md` in page headers and forms, `sm` in toolbars and cards.
- Disabled: normal colors, 50% opacity, a "not allowed" cursor, no hover change. Say why in a
  `title` when the reason is not obvious.

## Layout rules

- One obvious way to each destination: no page-header button that repeats a sidebar item.
- One design for every page. There is no second layout for "Full" pages, and pages do not branch
  on the mode.

## Page rules

Why these rules (the practice of Linear, Notion, Google Docs and Basecamp):
- **Few choices.** Every extra row or button makes each choice slower (Hick's law). Keep only
  what a team uses every week.
- **One obvious action per page.** One primary button tells people what the page is for. Other
  actions wait in one "…" menu.
- **Progressive disclosure.** Show the few things most people need; put the rest one click away
  ("Details", "Show", the "…" menu).
- **The text is the page.** Comments sit next to the text they are about, like comments in
  Google Docs, not in a thread at the bottom that people must scroll to and match by hand.
- **Calm look.** White space and type do the grouping, not boxes and borders. One accent color.

### The rows and the top bar

- Sidebar: `NAV` in `layout/nav.ts`: Home, Ideas, Tasks, Meetings, Decisions, Data,
  Experiments, Docs; Full adds Literature, Submissions, Log and Code (`full: true`). Flat rows, no
  group titles, no tabs. A row stays active on the pages it holds (`also`; for example Ideas holds
  Discussions, Data holds Issues and Data locations, Experiments holds All results, runs and
  steps). In Lite a Full page that is opened by URL marks its nearest row (`liteRow`) and shows
  the line "Part of Full Cairn. Turn off Cairn Lite in the sidebar to see it in the menu."
  Footer: Settings, Agents and the "Cairn Lite" switch. Do not add a row; put a new part under
  an existing row (`also`).
- The mode: `useLite()` from `layout/lite.ts` (`[lite, setLite]`, per person, remembered in this
  browser, on by default). It only filters the rows (`visibleNav`). The switch
  (`layout/LiteSwitch.tsx`) is shown in ONE place: the sidebar footer, and in the collapsed rail
  as the word "Lite" or "Full". Pages do not read it, with two small exceptions: the one-line
  note on the 4 Full pages (`pages/guide/FullNote.tsx`) and the type chips of Search (only the
  types of visible rows). There is no project setting and no backend field for the mode.
- Removed pages redirect (`routes.tsx`): Story, Map, Numbers, Status and This week open Home;
  Boards and Discussions open Ideas; Presentations open the presentations folder in All files;
  Live opens the Log; Literature Suggestions and Radar open Literature.
- Top bar: logo, project switcher, Search, "+ New", the bell, the avatar. "How Cairn works" and
  the theme are in the avatar menu.
- Create: one "+ New" menu (Idea, Question, Task, Meeting notes, Decision, Dataset, Data issue,
  Result, Doc).
  `openNewItem(kind)` from `layout/newItem.ts` opens a create form from anywhere in a project
  (`layout/NewItemHost.tsx` shows it). List pages use the same words ("New decision").

### List pages

- A page is `mx-auto max-w-4xl`, a `PageHeader` with one primary action, then the parts in
  `layout/LiteParts.tsx` (`LiteSection`, `LiteList`, `LiteRow`, `QuietStatus`, `Segmented`,
  `LiteSearch`). No filter bar: a search box and at most one or two small choices (a
  `Segmented` or one small select).
- Status is a colored dot plus a word, not a filled badge, with the same human word everywhere
  (`QuietStatus` and `statusWord`: "To do", "New", "Accepted").
- Tasks: three lanes (To do / Doing / Done; backlog shows in To do, review in Doing), one "Add a
  task" per lane, drag handle and "…" only on hover (always on touch screens), one list on phones.
- Empty states: one short sentence (`LiteEmpty`) and the one action that fills the page.

### Item pages

`EntityPageShell` is the one item page layout:

- **Header**: breadcrumb (it starts at the sidebar row), title, status, ONE meta line
  (author, date).
- **One main action** on the right, from `actions` (usually Edit).
- **One "…" menu** next to it: the page's own items first (`moreItems`), then Follow, Share with
  a link…, Create a GitHub issue (task, issue and decision only), and last the destructive items
  (Delete).
- **Properties**: give the shell `properties`; mark the 3-5 most useful rows `inline` (they show
  under the title). The "Status" row is the header status. The rest, and every empty property, go
  into a closed **Details** disclosure, together with `side`, Attachments, the item's file
  ("Open file") and the GitHub chips. Connections (links and backlinks) is open on the page,
  after the content. Dates show as text ("18 Nov 2026")
  and become a field on click.
- **No** side column, reactions, "Discussions about this" box, comment thread at the bottom, or
  in-page tabs. Secondary parts (a reproduce checklist, a run's metrics table) open on demand
  with a quiet "Show". Sections inside the page use a small `h2` (`text-sm font-semibold
  text-muted`).

### Comments in the margin

- Show the main text with `DocumentView`. Select text and press "Add a comment" for a comment on
  that passage; the "Add a comment" button in the margin header adds one on the whole page. The
  word is always "comment" (meeting "notes" are the text of a meeting).
- A page with several text fields (decision, idea, step, issue, run, dataset) uses ONE view with
  `sections` (one entry per field: `field`, `title`, `markdown`, `onEdit`): one margin, one
  comments header, one "Add a comment", and on phones all comments once at the end.
- One view per page lists the page comments (`pageNotes`). It also lists comments on a field that
  no view on screen shows. If no view lists them (no main text, or the edit form is open), the
  shell shows them in a small list (`docview/EntityNotes.tsx`). Rule: **no existing comment may
  disappear**.
- Narrow screens (by container width, not window width): the comments go below the text, not into
  a bottom sheet.
- Suggested edits can be accepted only on types whose text the backend can change
  (`SUGGEST_TYPES` in `DocumentView.tsx`); tasks, datasets, runs and steps take comments only.

### Shared parts of the pro round

- **Trust chip** (`TrustChip`, `useTrust`): the ONE computed trust signal of a result or run:
  "Checked by Tom" / "Needs a new check: <reason>" / "Made by agent, not reviewed" / "Not
  checked" / "Retracted". Same words everywhere (result and run pages, lists, Home, docs, share
  views). Run lists show it only when a check covers the run (quiet otherwise). No settings.
  On a result page the chip IS the header status (no "Checked" status word next to it); the
  line under it only says when, why and "What changed". A run page shows it only for a done
  run. An edit of a result's text does not make its evidence runs "need a new check".
- **Doing now** (Home) and **Running now** (Experiments): one row per thing going on: who
  ("claude-code (for Lena)") · what · since when. Hidden when empty. "Lost?" is computed.
- **To approve**: agent proposals with inline Accept / Decline (Home "For you", Inbox
  "To approve"). Only record-changing proposals wait; logging never waits. A draft result
  without evidence offers only Discard (the evidence rule).
- **Agent states of a task** name the person: "Waiting for Lena" (only Lena reads "Waiting
  for you"), "Agent working", "No update for 7 days" (computed after 48 h without a sign of
  life; a wrap-up or a finished step ends "working"). The Log never says "you".
- **Missing: ...** (`MissingLine`): one quiet line under the title; each word links to
  `?fix=<key>`, which opens Details (or the Extract preview of a meeting).
- **Similar items** (`SimilarItems`): one quiet strip under a title field ("Has this been
  tried?"), hidden when nothing is close.
- **Compare** (`/experiments/compare?runs=a,b,c`, under the Experiments row): one plain table,
  one column per run (seeds folded), "Only differences" on by default, the group baseline as the
  reference column, deltas colored by the metric's goal, "…" › Copy as Markdown / LaTeX / CSV.
  No charts: curves stay in W&B.
- **Data chain** (`DataChain` on a dataset page): dataset -> the runs that used it (with the
  version, and "changed since") -> the results built on them, with their trust chip.
- **Agent work sessions** (Agents page, `SessionCards`): one card per sitting of an agent, with
  its wrap-up note, items and diff, and "Mark reviewed" (with Undo). An item made in a session
  shows "part of session …" (`SessionLine`).
- **Live numbers in docs**: cards, values and tables carry `docview-live`; orange means an open
  issue affects the number. "Freeze numbers" makes them plain text (Undo restores).
- **Keys (P5)**: G then a letter opens a row (the letter is in the sidebar tooltip), C creates,
  E edits, L logs a step, J/K move between rows (`data-row`), ? shows the cheat sheet. Menus
  show keys at the right (`MenuItem.shortcut`).
- **Undo over "Are you sure?" (P6)**: act at once, then `useUndoToast()` with the compensating
  write (task moves, resolve comment, inbox Done and Snooze, mark reviewed, archive, mark as the
  answer). Keep `ConfirmDialog` for real deletes and permission changes.

### Connections and loose ends

- **Connections** (`components/connections/`): open on every item page (after the content; on a
  result right under Evidence), never inside the closed Details; Lite and Full. It loads when it
  comes near the screen. Header: List | Graph (remembered per browser; a phone always opens on
  List; 3 boxes or fewer open on List inline), Add link, Expand (full screen, with the whole
  title of the item). Below: only the modes the item type has ("How we got here", "What depends
  on this", "For and against", "Nearby"), a Back trail after a re-centre, and the one health
  line per mode (amber triangle only when it names something weak).
- **List**: stacked rows, never a wide table: title (wraps), then type, status, checked or not,
  "Needs a new check: <cause>", owner, last change, then the path from the focus ("via Training
  tiles › 14 runs"). "What depends on this" groups by type, results, decisions and docs first,
  runs and steps folded ("Show 15 runs"). For and against puts the title first, the stance under it.
- **Graph**: a fixed compass layout (left = what it rests on, right = what rests on it, top =
  part of, bottom = loose links; For on the left, Against on the right). Never force-directed.
  Six family tokens `--g-data`, `--g-work`, `--g-claim`, `--g-think`, `--g-problem`,
  `--g-source` (+ `--g-other`), stance tokens `--g-supports`, `--g-opposes`, `--g-informs`,
  line tokens `--g-lineage`, `--g-loose`, and `--g-suspect` for the amber ring (light and dark
  values in `index.css`). Families: data = dataset, pointer, location; work = step, run, repo;
  claim = result; think = idea, question, decision; problem = issue, review point; source =
  paper, doc, meeting, chapter, submission. Four edge styles only: lineage (`derived_from`,
  `produced_by`) solid grey with an arrow; evidence solid in the stance colour; problem
  (`affects`, `fixes`) `--g-problem` dotted; loose (`relates`, `mentions`, `part_of`, `tracks`)
  thin `--g-loose`.
  Rings: solid = checked (and a check icon), thin = not checked (dashed-circle icon), struck
  through with its status word = failed / retracted / deprecated, amber with "!" = "Needs a new
  check" (the trust chip's words; the cause is in the list rows and the hover text). Edge words
  read along the arrow, from what came first: "used by", "produced", "evidence for", "basis
  for", "mentioned in", "+ supports", "- contradicts", "~ informs"; every edge has one. Boxes
  show 2 title lines (3 in full screen, wider boxes). Edges that would point back against the
  flow are quiet and unlabelled. The opening view fits the picture when it stays readable, else
  a "More" cue at the cut edge pans there. "What depends on this" folds the runs and steps of
  each column into one box ("14 runs").
  Dashed = an agent link no person confirmed ("claude-code (for Lena)" on hover). Click
  re-centres, Cmd/Ctrl-click opens, Enter and arrow keys work, hover fades the rest (faded, never
  hidden). `prefers-reduced-motion` turns off the re-centre animation. Layout rules: columns by
  distance, rows by type then date, the same picture on every load; at most 40 boxes, 5 or more
  siblings of one type and rel become one cluster box ("12 runs", count by status, best metric)
  that opens as a list.
- **Entry points**: "How do we know this?" (result and run pages, opens How we got here), the
  issue page "What does this break?", the palette "Connections of ...". No global map.
- **Loose ends** (Home, below "Where we stand"): fixed rules, at most 5 rows + "Show all", one
  action per row + Ignore (team-wide, with Undo), one closed line when empty.
- **For and against line**: one quiet line on idea and result rows, the same words as the
  graph ("2 support (1 checked) · 1 contradicts").

### Words (one per action)

- Create: "New result", "New decision", … (the "+ New" menu says the type). Proposals: "Accept"
  / "Decline" everywhere (Home, Inbox, the item page). Draft results: "Share" / "Discard".
- Statuses in text use `statusWord` ("To do", "Done"); the server writes the same words in
  event summaries (`cairn.enums.status_word`).
- Show or hide extra rows: "Show closed" / "Hide closed".

### Look

- Fewer boxes: white space and headings group things, not cards inside cards. Lists are
  `LiteList` rows with thin dividers; properties use `PropertiesPanel variant="list"` (no box).
- One accent color (teal) for the primary button, the active row, links and focus. Meaning
  colors only for meaning; at most one colored status per row.
- Keep the type scale, tokens and accessibility rules below. Every icon-only control (drag
  handle, "…", the rail switch) keeps its `aria-label` and a visible focus ring.
- Do not dim text with `opacity` (done cards, old rows): use `text-muted` on the title instead,
  so the contrast stays at 4.5:1.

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

## What `make check` and `npm --prefix web test` enforce

- `npm --prefix web test` runs the TypeScript check and `web/scripts/check-design.mjs`.
- No `text-[10px]` or `text-[11px]` anywhere in `web/src` (also checked by
  `tests/test_design_system.py` in `make test`), and no other font sizes below 12 px.
- No raw `amber-`, `sky-`, `pink-`, `emerald-` color classes outside `index.css`.
- The JS budget of the doc read view (`web/scripts/check-bundle.mjs`).
