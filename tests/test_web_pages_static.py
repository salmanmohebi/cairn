"""Source checks of the page polish (PLAN B3, B4, B5, A6, A13 Kanban, SPEC-V2 U.2).

They read the frontend sources, so they run in every `make test` without a browser. The real
behaviour (layout at 1280 and 390 px, the popover, inline edit, Kanban moves) is checked in the
browser by tests/test_ui_pages.py (CAIRN_UI_TESTS=1).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

PAGES = Path(__file__).resolve().parents[1] / "web" / "src" / "pages"
COMPONENTS = PAGES.parent / "components"


def src(rel: str) -> str:
    return (PAGES / rel).read_text(encoding="utf-8")


# B3: list pages that use the one FilterBar (Steps is owned by another lane)
FILTER_PAGES = [
    "tasks/BoardPage.tsx",
    "data/IssuesPage.tsx",
    "ideas/IdeasPage.tsx",
    "docs/DocsPage.tsx",
    "log/ResultsPage.tsx",
    "talk/ThreadsPage.tsx",
    "tasks/DecisionsPage.tsx",
    "log/RunsPage.tsx",
    "data/DatasetsPage.tsx",
    "ideas/BoardsPage.tsx",
    "submissions/SubmissionsPage.tsx",
]

# B5: entity pages with the shared properties panel in the side column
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


def test_filter_bar_component_has_the_parts():
    text = (COMPONENTS / "FilterBar.tsx").read_text(encoding="utf-8")
    for part in (
        "search",
        "filters",
        "sort",
        "view",
        "aria-pressed",
        'role="dialog"',
        "Clear filters",
        "data-filterbar",
    ):
        assert part in text, part
    # phones: active chips and sort/view are hidden next to the bar and shown in the popover
    assert "hidden min-w-0 flex-1 flex-wrap items-center gap-1.5 sm:flex" in text
    assert 'className="block sm:hidden"' in text


@pytest.mark.parametrize("rel", FILTER_PAGES)
def test_list_pages_use_the_filter_bar(rel):
    text = src(rel)
    assert "<FilterBar" in text
    # filters are never underline tabs (tabs only for sub-pages)
    assert "<Tabs" not in text
    # no second home-made search box next to it
    assert "<Search size={1" not in text


@pytest.mark.parametrize("rel", ENTITY_PAGES)
def test_entity_pages_use_the_properties_panel(rel):
    text = src(rel)
    # the panel itself, or its rows given to EntityPageShell (`properties`), which renders the
    # panel in Full and the Lite layout (status in the header, key rows inline, rest in Details)
    assert "<PropertiesPanel" in text or "properties={" in text
    assert "SideProp" not in text and "PropRow" not in text


def test_entity_shell_renders_properties_in_both_modes():
    shell = (COMPONENTS / "EntityPageShell.tsx").read_text(encoding="utf-8")
    assert "{properties && <PropertiesPanel {...properties} />}" in shell  # Full: side column
    assert 'variant="list"' in shell and "<details" in shell  # Lite: inline rows + Details
    assert "useLite()" in shell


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
    for label in ('label="Kind"', 'label="Stage"', 'label="Assignee"', 'label="Workaround"'):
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
        "docs/DocsPage.tsx",
        "talk/ThreadsPage.tsx",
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
    # Data: Locations is a sub-page tab, not a header button (U.2)
    datasets = src("data/DatasetsPage.tsx")
    assert "/locations`} icon=" not in datasets
    assert "<DataTabs" in datasets and "<DataTabs" in src("data/LocationsPage.tsx")
    # the top bar has the guide link already
    assert 'to="/guide"' not in src("projects/ProjectsPage.tsx")


def test_storage_line_in_project_settings():
    text = src("settings/ProjectSettingsPage.tsx")
    assert "/storage`" in text and "data-storage-line" in text


def test_doc_excerpts_hide_link_syntax():
    text = src("docs/DocsPage.tsx")
    assert "plainLinks(d.excerpt)" in text


def test_cairn_lite_is_the_default_with_eight_rows():
    layout = PAGES.parent / "layout"
    assert "useCollapsed(LITE_KEY, true)" in (layout / "lite.ts").read_text(encoding="utf-8")
    nav = (layout / "nav.ts").read_text(encoding="utf-8")
    block = nav[
        nav.index("export const LITE_NAV") : nav.index("];", nav.index("export const LITE_NAV"))
    ]
    labels = re.findall(r'label: "([^"]+)"', block)
    assert labels == [
        "Home",
        "Ideas",
        "Tasks",
        "Meetings",
        "Decisions",
        "Data",
        "Experiments",
        "Docs",
    ]
