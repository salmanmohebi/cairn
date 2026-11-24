"""Source checks of the pages: one design for Lite and Full, the removed parts stay removed,
and the page polish (properties, forms, Kanban).

They read the frontend sources, so they run in every `make test` without a browser. The real
behaviour (layout at 1280 and 390 px, inline edit, Kanban moves) is checked in the browser by
tests/test_ui_pages.py (CAIRN_UI_TESTS=1).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PAGES = Path(__file__).resolve().parents[1] / "web" / "src" / "pages"
COMPONENTS = PAGES.parent / "components"


def src(rel: str) -> str:
    return (PAGES / rel).read_text(encoding="utf-8")


WEB = PAGES.parent

# list pages: the one calm design (layout/LiteParts.tsx), no filter bar
LIST_PAGES = [
    "tasks/DecisionsPage.tsx",
    "ideas/IdeasPage.tsx",
    "docs/DocsPage.tsx",
    "docs/MeetingsPage.tsx",
    "data/DatasetsPage.tsx",
    "literature/PapersPage.tsx",
    "submissions/SubmissionsPage.tsx",
    "repos/ReposPage.tsx",
    "log/TimelinePage.tsx",
]

# the pages of the 4 Full Cairn rows: they show the one-line note in Lite
FULL_ROW_PAGES = [
    "literature/PapersPage.tsx",
    "submissions/SubmissionsPage.tsx",
    "log/TimelinePage.tsx",
    "repos/ReposPage.tsx",
]

# removed parts: their page files must not come back (their vault files and DB rows stay)
REMOVED_PAGES = [
    "story",
    "graph/GraphPage.tsx",
    "overview",
    "digest",
    "status",
    "presentations",
    "ideas/BoardsPage.tsx",
    "ideas/BoardPage.tsx",
    "ideas/BoardForm.tsx",
    "log/ActivityPage.tsx",
    "log/reactionGroups.ts",
    "literature/SuggestionsPage.tsx",
    "literature/RadarPage.tsx",
]

# import paths of removed modules that no file may import any more
REMOVED_IMPORTS = re.compile(
    r'from "[^"]*(?:pages/(?:story|overview|digest|status|presentations)/|pages/graph/GraphPage'
    r"|ideas/Board(?:s?Page|Form)|log/(?:ActivityPage|reactionGroups)|literature/(?:Suggestions|Radar)Page"
    r"|layout/LiteSwitch|components/(?:CommentsPanel|Reactions|SideColumn)|slots/(?:AddToDeckButton|ChapterChip"
    r'|PresentationButton)|docview/Presence|talk/DiscussionsAbout|data/AnnotationsPanel)"'
)


def _web_files():
    for p in sorted(WEB.rglob("*")):
        if p.suffix in {".ts", ".tsx"} and p.is_file():
            yield p


# B5: entity pages give their properties to EntityPageShell
ENTITY_PAGES = [
    "tasks/TaskPage.tsx",
    "tasks/DecisionPage.tsx",
    "ideas/IdeaPage.tsx",
    "data/IssuePage.tsx",
    "data/DatasetPage.tsx",
    "talk/ThreadPage.tsx",
    "literature/PaperPage.tsx",
    "submissions/SubmissionPage.tsx",
    "log/StepPage.tsx",
]


@pytest.mark.parametrize("rel", LIST_PAGES)
def test_list_pages_use_the_one_design(rel):
    text = src(rel)
    assert 'from "@/layout/LiteParts"' in text
    assert "<FilterBar" not in text
    # filters are never underline tabs
    assert "<Tabs" not in text
    # one design: a page never picks a layout by mode
    assert "useLite" not in text


@pytest.mark.parametrize("rel", FULL_ROW_PAGES)
def test_full_row_pages_show_the_note(rel):
    assert "<FullNote />" in src(rel)
    note = src("guide/FullNote.tsx")
    assert "Part of Full Cairn. Turn off Cairn Lite in the sidebar to see it in the menu." in note


def test_pages_do_not_branch_on_the_mode():
    # only the one-line note of the Full pages and the search type chips (types of the visible
    # rows) read the mode
    users = {
        str(p.relative_to(PAGES))
        for p in PAGES.rglob("*.tsx")
        if "useLite" in p.read_text(encoding="utf-8")
    }
    assert users <= {"guide/FullNote.tsx", "search/SearchPage.tsx"}, sorted(users)


@pytest.mark.parametrize("rel", REMOVED_PAGES)
def test_removed_pages_are_gone(rel):
    assert not (PAGES / rel).exists(), rel


def test_no_file_imports_a_removed_module():
    bad = [
        f"{p.relative_to(WEB)}: {m.group(0)}"
        for p in _web_files()
        for m in REMOVED_IMPORTS.finditer(p.read_text(encoding="utf-8"))
    ]
    assert bad == []


def test_old_urls_redirect():
    routes = (WEB / "routes.tsx").read_text(encoding="utf-8")
    for old in ("digest", "status", "story", "graph", "overview"):
        assert f'"{old}"' in routes, old
    for path, target in (
        ('"boards"', 'inProject("ideas")'),
        ('"discussions"', 'inProject("ideas?show=questions")'),
        ('"literature/suggestions"', 'inProject("literature?show=suggested")'),
        ('"literature/radar"', 'inProject("literature")'),
        ('"activity"', 'inProject("timeline")'),
        ('"presentations"', 'inProject("files/presentations")'),
    ):
        line = next(ln for ln in routes.splitlines() if f"path: {path}" in ln)
        assert target in line, path
    # the removed pages are not routes any more
    for page in (
        "StoryPage",
        "GraphPage",
        "OverviewPage",
        "DigestPage",
        "StatusPage",
        "BoardsPage",
        "ActivityPage",
        "PresentPage",
    ):
        assert page not in routes, page


def test_literature_has_suggested_on_the_papers_page():
    text = src("literature/PapersPage.tsx")
    assert 'title="Suggested"' in text and 'show") === "suggested"' in text
    assert "useAcceptSuggestion" in text and "useRejectSuggestion" in text
    # no radar any more
    assert "Radar" not in text and "radar" not in src("literature/shared.tsx").lower()


def test_log_has_range_and_who_filters_only():
    text = src("log/TimelinePage.tsx")
    for label in ('"Today"', '"7 days"', '"30 days"', 'aria-label="Who"'):
        assert label in text, label
    for gone in ("Swimlanes", "useLifecycle", "STAGES", "Include reactions", "KIND_GROUPS"):
        assert gone not in text, gone


def test_code_page_connects_in_settings():
    text = src("repos/ReposPage.tsx")
    assert "/settings#github" in text
    assert "ConnectRepoModal" not in text
    # the form stays for Project settings › GitHub
    assert "export function ConnectRepoModal" in src("repos/shared.tsx")


@pytest.mark.parametrize("rel", ENTITY_PAGES)
def test_entity_pages_use_the_properties_panel(rel):
    text = src(rel)
    # the panel itself, or its rows given to EntityPageShell (`properties`), which renders the
    # panel in Full and the Lite layout (status in the header, key rows inline, rest in Details)
    assert "<PropertiesPanel" in text or "properties={" in text
    assert "SideProp" not in text and "PropRow" not in text


def test_entity_shell_has_one_layout():
    shell = (COMPONENTS / "EntityPageShell.tsx").read_text(encoding="utf-8")
    assert "<PropertiesPanel" in shell and "<details" in shell  # inline rows + Details
    assert "FullShell" not in shell and "useLite" not in shell
    for gone in ("liteActions", "liteMoreItems", "showReactions", "showDiscussions"):
        assert gone not in shell, gone


def test_properties_panel_edits_in_place():
    text = (COMPONENTS / "PropertiesPanel.tsx").read_text(encoding="utf-8")
    assert "min-h-8" in text  # 32 px rows
    assert '"select"' in text and '"date"' in text and '"text"' in text
    assert "<select" in text and "aria-label={row.label}" in text


@pytest.mark.parametrize("rel", ["data/IssueForm.tsx", "data/DatasetForm.tsx", "log/StepPage.tsx"])
def test_forms_hide_rare_fields_and_show_the_shortcut(rel):
    text = src(rel)
    assert "<MoreDetails" in text
    assert "<FormFooter" in text
    assert "isSubmitShortcut" in text


def test_issue_form_shows_the_main_fields_first():
    text = src("data/IssueForm.tsx")
    more = text.index("<MoreDetails")
    for label in (
        'label="Title"',
        'label="What is wrong?"',
        "What does it affect?",
        'label="Severity"',
    ):
        assert text.index(label) < more, label
    for label in ('label="Kind"', 'label="Assignee"', 'label="Workaround"'):
        assert text.index(label) > more, label


def test_dataset_form_shows_the_main_fields_first():
    text = src("data/DatasetForm.tsx")
    more = text.index("<MoreDetails")
    for label in ('label="Name"', 'label="Role"', 'label="Description"', 'label="Source"'):
        assert text.index(label) < more, label
    for label in ('label="Short name"', 'label="Status"', 'label="License"', 'label="Version"'):
        assert text.index(label) > more, label


def test_kanban_is_keyboard_friendly():
    text = src("tasks/KanbanBoard.tsx")
    assert "setActivatorNodeRef" in text and "GripVertical" in text  # drag only from the handle
    assert '"Move to"' in text  # a Move menu on each card
    assert 'e.key !== "["' in text and '"]"' in text  # [ and ] keys
    assert "announcements" in text and "TASK_STATUS_LABELS" in text
    assert "DONE_VISIBLE = 20" in text and "Show older" in text
    assert "opacity-80" not in text
    # one link per card, no click handler on the card itself (no nested interactive elements)
    assert "onClick={() => !overlay && navigate(url)}" not in text


def test_typelabel_in_search_and_inbox():
    for rel in ("search/SearchPage.tsx", "talk/InboxPage.tsx"):
        text = src(rel)
        assert "typeLabel(" in text
        assert "ENTITY_LABELS" not in text
    # the inbox shows the project name, not its short name
    assert "projectNames.get(n.project_slug)" in src("talk/InboxPage.tsx")


def test_wikilink_syntax_moved_to_formatting_help():
    pattern = re.compile(r"(description|hint)=[^\n]*\[\[(issue|run|type|Title|Doc title)")
    for rel in (
        "talk/shared.tsx",
        "tasks/shared.tsx",
        "tasks/TaskPage.tsx",
        "ideas/shared.tsx",
        "ideas/IdeaPage.tsx",
        "submissions/SubmissionPage.tsx",
    ):
        text = src(rel)
        assert not pattern.search(text), rel
        assert "<FormattingHelp" in text, rel


def test_no_duplicate_navigation_in_headers():
    # Data links to its data locations; there are no Data tabs any more
    assert "/locations" in src("data/DatasetsPage.tsx")
    assert not (PAGES / "data/DataTabs.tsx").exists()
    # the top bar has the guide link already
    assert 'to="/guide"' not in src("projects/ProjectsPage.tsx")


def test_storage_line_in_project_settings():
    text = src("settings/ProjectSettingsPage.tsx")
    assert "/storage`" in text and "data-storage-line" in text


def test_doc_excerpts_hide_link_syntax():
    text = src("docs/DocsPage.tsx")
    assert "plainLinks(d.excerpt)" in text


def test_cairn_lite_is_the_default_with_eight_rows_and_full_adds_four():
    layout = PAGES.parent / "layout"
    assert "useCollapsed(LITE_KEY, true)" in (layout / "lite.ts").read_text(encoding="utf-8")
    nav = (layout / "nav.ts").read_text(encoding="utf-8")
    block = nav[nav.index("export const NAV") : nav.index("];", nav.index("export const NAV"))]
    rows = re.findall(r'\{ label: "([^"]+)"[^\n]*', block)
    labels = [r for r in rows]
    full = [ln.split('"')[1] for ln in block.splitlines() if "full: true" in ln]
    assert [x for x in labels if x not in full] == [
        "Home",
        "Ideas",
        "Tasks",
        "Meetings",
        "Decisions",
        "Data",
        "Experiments",
        "Docs",
    ]
    assert full == ["Literature", "Submissions", "Log", "Code"]


def test_the_lite_switch_is_only_in_the_sidebar():
    users = sorted(
        str(p.relative_to(WEB))
        for p in _web_files()
        if re.search(r'from "[^"]*LiteSwitch"', p.read_text(encoding="utf-8"))
    )
    assert users in ([], ["layout/Sidebar.tsx"]), users
    assert "useLite" not in (WEB / "pages/settings/UserSettingsPage.tsx").read_text(
        encoding="utf-8"
    )
    assert "useLite" not in (WEB / "layout/UserMenu.tsx").read_text(encoding="utf-8")
