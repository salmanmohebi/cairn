"""Design-system rules for the frontend (PLAN B2, A13, A14; docs/DESIGN.md).

Plain file checks, so they run in every `make test`. `make check` runs the same rules with
`node web/scripts/check-design.mjs`; the JS budget check (`web/scripts/check-bundle.mjs`) needs a
build and runs in `make check` and in tests/test_ui_components.py.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src"

SMALL_TEXT = re.compile(r"\btext-\[(\d+(?:\.\d+)?)px\]")
RAW_COLOR = re.compile(
    r"(?<![\w-])(?:[a-z-]+:)*(?:bg|text|border|ring|from|to|via|fill|stroke|outline|shadow|decoration"
    r"|accent|divide|placeholder|caret)-(?:amber|sky|pink|emerald)-\d{2,3}\b"
)


def _files():
    for p in sorted(SRC.rglob("*")):
        if p.suffix in {".ts", ".tsx", ".css"} and p.is_file():
            yield p


def _hits(pattern: re.Pattern[str], *, skip_css: bool = False, keep=lambda m: True) -> list[str]:
    out = []
    for p in _files():
        if skip_css and p.name == "index.css":
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            for m in pattern.finditer(line):
                if keep(m):
                    out.append(f"{p.relative_to(SRC)}:{i}: {m.group(0)}")
    return out


def test_no_font_size_below_12px():
    hits = _hits(SMALL_TEXT, keep=lambda m: float(m.group(1)) < 12)
    assert hits == [], "use text-meta (12 px), see docs/DESIGN.md:\n" + "\n".join(hits)


def test_meta_size_has_no_odd_arbitrary_sizes():
    # text-[12.5px] and text-[13px] were replaced by the meta size (B2)
    hits = _hits(SMALL_TEXT, keep=lambda m: m.group(1) in {"12.5", "13"})
    assert hits == [], "\n".join(hits)


def test_no_raw_palette_colors_outside_index_css():
    hits = _hits(RAW_COLOR, skip_css=True)
    assert hits == [], "use a token from web/src/index.css:\n" + "\n".join(hits)


def test_tokens_exist_in_index_css():
    css = (SRC / "index.css").read_text(encoding="utf-8")
    for token in (
        "--text-title",
        "--text-section",
        "--text-body",
        "--text-meta",
        "--text-prose",
        "--radius-control",
        "--radius-card",
    ):
        assert token in css, token
    # dark colors from B2 and the muted text contrast fix from A13
    dark = css[css.index(".dark {") :]
    dark = dark[: dark.index("}")]
    for pair in (
        "--c-surface: #1c1c1a",
        "--c-subtle: #262522",
        "--c-line: #34322e",
        "--c-line-strong: #4a4843",
        "--c-muted: #aaa59e",
    ):
        assert pair in dark, pair
    assert "@media (prefers-reduced-motion: reduce)" in css
    assert ".note-card" not in css  # the sticky-note colors went with the removed boards


def test_read_views_do_not_import_heavy_libraries_statically():
    """A14: DocumentView, Markdown and DocPage load CodeMirror, KaTeX and Mermaid with import()."""
    static_import = re.compile(r'^import\s+(?!type\b)[^;]*?from\s+"([^"]+)"', re.M | re.S)
    side_effect_import = re.compile(r'^import\s+"([^"]+)"', re.M)
    heavy = re.compile(
        r"codemirror|@uiw/|katex|rehype-katex|rehype-highlight|highlight\.js|mermaid|docs/MarkdownEditor|\./MarkdownEditor|/LiveEditor|/DocEditor|livePreview"
    )
    for rel in (
        "components/DocumentView.tsx",
        "components/Markdown.tsx",
        "pages/docs/DocPage.tsx",
        "pages/docs/MeetingPage.tsx",
        "components/docview/index.ts",
    ):
        text = (SRC / rel).read_text(encoding="utf-8")
        mods = static_import.findall(text) + side_effect_import.findall(text)
        bad = [m for m in mods if heavy.search(m)]
        assert bad == [], f"{rel} imports {bad} statically"


def test_modal_and_palette_use_the_focus_trap():
    for rel in (
        "components/Modal.tsx",
        "components/CommandPalette.tsx",
    ):
        assert "useFocusTrap(" in (SRC / rel).read_text(encoding="utf-8"), rel
    modal = (SRC / "components/Modal.tsx").read_text(encoding="utf-8")
    assert "aria-labelledby" in modal


def test_entity_shell_has_one_more_menu_without_decks():
    # one "…" header menu: Share with a link, Create a GitHub issue and the page's own items.
    # Presentations were removed, so there is no "Add to presentation" any more.
    shell = (SRC / "components/EntityPageShell.tsx").read_text(encoding="utf-8")
    assert "useShareAction(target)" in shell
    assert "useGitHubIssueAction(target)" in shell
    assert 'label="More actions"' in shell
    for gone in ("useAddToDeckAction", "<PresentationButton", "<AddToDeckButton", "ChapterChip"):
        assert gone not in shell, gone
    for rel in (
        "components/slots/AddToDeckButton.tsx",
        "components/slots/PresentationButton.tsx",
        "components/slots/ChapterChip.tsx",
    ):
        assert not (SRC / rel).exists(), rel


def test_no_deck_libraries():
    pkg = (ROOT / "web" / "package.json").read_text(encoding="utf-8")
    assert "@marp-team/marp-core" not in pkg and "pptxgenjs" not in pkg
    assert "mathjax" not in (ROOT / "web" / "vite.config.ts").read_text(encoding="utf-8")
    assert '"test": "npm run typecheck && npm run check:design"' in pkg
