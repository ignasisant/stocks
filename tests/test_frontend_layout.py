"""Layout rules for the React shell that a screenshot would catch too late."""

import re
from pathlib import Path

STYLES = Path(__file__).resolve().parents[1] / "frontend/app/src/styles.css"


def _block(css: str, selector: str) -> str:
    match = re.search(rf"(?m)^{re.escape(selector)}\s*\{{([^}}]*)\}}", css)
    assert match, f"{selector} not found in styles.css"
    return match.group(1)


def test_main_column_is_never_capped():
    """On a desktop the page runs to the right edge; only an open chat drawer
    takes room (it pads the shell), never a margin kept up front."""
    main = re.sub(r"/\*.*?\*/", "", _block(STYLES.read_text(), ".ag-main"), flags=re.S)
    assert not re.search(r"(?m)^\s*max-width\s*:", main)


APP = STYLES.parent

# Each hand-drawn chart's scrub surface and the hover box it opens. A chart
# with a frame of its own docks the touch reading in a strip that frame
# reserves (frame, tip); the Home spark, a few lines tall, lifts it above.
_TOUCH_CHARTS = [
    (
        "pages/portfolio/portfolio.css",
        ".pf-plot > svg",
        ".pf-scrub > .pf-tip.pf-tip-x",
        ".pf-scrub",
    ),
    ("pages/ticker/ticker.css", ".tk-svg", ".tk-plot .tk-tip", ".tk-plot"),
    ("pages/home/home.css", ".hm-spark-wrap", ".hm-spark-tip", None),
]


def _touch_rule(css: str, selector: str) -> str | None:
    block = re.search(r"@media \(hover: none\) \{(.*?)\n\}", css, re.S)
    if not block:
        return None
    rule = re.search(rf"(?m)^\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", block.group(1))
    return rule.group(1) if rule else None


def test_charts_scrub_under_a_finger():
    """On a phone a chart is read by dragging a finger across it: the surface
    must keep vertical scrolling but own the sideways drag, a held finger must
    not select its labels or open iOS's callout, and the reading must open
    clear of the fingertip wherever the device cannot hover — in a strip at
    the top of the chart's own frame, its height reserved so nothing jumps and
    nothing above the chart is covered, or above a frameless spark."""
    for path, surface, tip, frame in _TOUCH_CHARTS:
        css = (APP / path).read_text()
        rules = _block(css, surface)
        assert re.search(r"touch-action\s*:\s*pan-y", rules), (path, surface)
        assert re.search(r"-webkit-touch-callout\s*:\s*none", rules), (path, surface)
        assert re.search(r"(?m)^\s*user-select\s*:\s*none", rules), (path, surface)
        touch = _touch_rule(css, tip)
        assert touch is not None, (path, tip)
        if frame is None:
            assert re.search(r"bottom\s*:\s*calc\(100%", touch), (path, tip)
            continue
        assert re.search(r"(?m)^\s*top\s*:\s*0\s*;", touch), (path, tip)
        assert re.search(r"(?m)^\s*height\s*:", touch), (path, tip)
        assert re.search(r"overflow\s*:\s*hidden", touch), (path, tip)
        reserve = _touch_rule(css, frame)
        assert reserve and re.search(r"padding-top\s*:", reserve), (path, frame)


# Every control measured under 44px at 390px, and where its touch sizing lives.
_TOUCH_TARGETS = [
    ("pages/portfolio/portfolio.css", ".pf-legend-btn", r"min-height\s*:\s*44px"),
    ("pages/portfolio/portfolio.css", ".pf-sort-dir", r"min-height\s*:\s*44px"),
    (
        "pages/portfolio/portfolio.css",
        ".pf-sortbar .pf-dropdown",
        r"min-height\s*:\s*44px",
    ),
    ("pages/ticker/ticker.css", ".tk-legend-btn", r"min-height\s*:\s*44px"),
    ("ui/ui.css", ".ag-toggle", r"min-height\s*:\s*44px"),
    ("pages/earnings/earnings.css", ".earn-chip::before", r"inset\s*:\s*-4px"),
    ("pages/home/home.css", ".hm-link::before", r"inset\s*:\s*-14px"),
    ("pages/home/home.css", ".hm-customize::before", r"inset\s*:\s*-8px"),
    ("ui/ui.css", ".ag-tab", r"min-height\s*:\s*44px"),
    # A segmented track's options touch edge to edge: a native 32pt row.
    ("ui/ui.css", ".ag-seg-opt", r"min-height\s*:\s*32px"),
    ("ui/ui.css", ".ag-kpi-help::before", r"inset\s*:\s*-15px"),
    ("pages/sector/sector.css", ".ag-sec-controls > summary", r"min-height\s*:\s*44px"),
    ("pages/profile/profile.css", ".pr-signout", r"min-height\s*:\s*44px"),
    ("pages/profile/profile.css", ".pr-more > summary", r"min-height\s*:\s*44px"),
    ("chat/chat.css", ".ag-chat-thumb", r"min-height\s*:\s*44px"),
    ("pages/ticker/ticker.css", ".tk-icon", r"min-height\s*:\s*44px"),
    ("pages/ticker/ticker.css", ".tk-more-item", r"min-height\s*:\s*44px"),
    ("pages/ticker/ticker.css", ".tk-ai", r"min-height\s*:\s*44px"),
    ("ui/journal.css", ".ag-jr-fold", r"min-height\s*:\s*44px"),
    ("pages/today/today.css", ".td-icon-btn", r"min-height\s*:\s*44px"),
    ("pages/today/today.css", ".td-toggle", r"min-height\s*:\s*44px"),
    ("pages/today/today.css", ".td-more-btn", r"min-height\s*:\s*44px"),
    ("chat/chat.css", ".ag-chat-icon", r"min-height\s*:\s*44px"),
    ("chat/chat.css", ".ag-chat-back", r"min-height\s*:\s*44px"),
    ("styles.css", ".ag-nav-fold", r"min-height\s*:\s*44px"),
    ("pages/portfolio/portfolio.css", ".pf-donut-detail-close", r"min-height\s*:\s*44px"),
    ("styles.css", ".ag-x", r"height\s*:\s*44px"),
    ("pages/earnings/earnings.css", ".earn-dots", r"min-height\s*:\s*44px"),
]


def test_controls_reach_a_finger():
    """A fingertip is ~44px: the small controls (period buttons, chips, legend
    rows, links, folds) grow, or gain an invisible inset, wherever the pointer
    is coarse, and stay as compact as they were under a mouse."""
    for path, selector, rule in _TOUCH_TARGETS:
        css = (APP / path).read_text()
        coarse = re.findall(r"@media \(pointer: coarse\) \{(.*?)\n\}", css, flags=re.S)
        assert any(selector in block and re.search(rule, block) for block in coarse), (
            path,
            selector,
        )


def test_shell_respects_phone_chrome():
    """The document draws under the notch (`viewport-fit=cover`), so what is
    fixed to an edge pads itself by the safe area; the shell's height is the
    dynamic viewport's; and the page's foot clears the tab bar plus the
    assistant's launcher, which would otherwise sit on the last row."""
    html = (APP.parent / "index.html").read_text()
    assert "viewport-fit=cover" in html
    assert 'name="theme-color"' in html

    css = STYLES.read_text()
    assert re.search(r"min-height\s*:\s*100dvh", _block(css, ".ag-shell"))
    phone = css[css.index("@media (max-width: 640px)") :]
    main = _block(phone.replace("\n  .", "\n.").replace("\n    ", "\n"), ".ag-main")
    assert "--dock" in main and "safe-area-inset-top" in main
    assert "safe-area-inset-bottom" in phone

    chat = (APP / "chat/chat.css").read_text()
    assert "safe-area-inset-bottom" in _block(chat, ".ag-chat-fab")
    assert re.search(r"bottom\s*:\s*calc\(76px \+ env\(safe-area-inset-bottom\)", chat)


def _stylesheets():
    """Every stylesheet the app ships, comments stripped."""
    files = sorted(APP.rglob("*.css"))
    for path in files:
        yield (
            path.relative_to(APP),
            re.sub(r"/\*.*?\*/", "", path.read_text(), flags=re.S),
        )


# Paths allowed below the floor, each with its reason. Empty on purpose: a
# phone reads nothing under 11px, and a decorative mark that wants less should
# say so here rather than slip in.
_TINY_TEXT_ALLOWED: set[str] = set()


# An `em` size is a share of its parent's, and the parent may be as small as
# the 13px table cell (`--ag-fs-md`): measured against that, not against 16.
_EM_PARENT_PX = 13


def test_no_text_below_the_phone_floor():
    """At 390px 9-10px text is unreadable. `--ag-fs-2xs` (the design token, 11px
    in ds.py) is the floor; a literal size under 11px / 0.6875rem, an `em` share
    that takes a 13px parent under it, or a token fallback under it, fails here.
    So does SVG or inline-style text in a component (`fontSize`), which no
    stylesheet sees."""
    bad = []
    for path, css in _stylesheets():
        if str(path) in _TINY_TEXT_ALLOWED:
            continue
        for decl in re.findall(r"font(?:-size)?\s*:\s*([^;}]*)", css):
            for num, unit in re.findall(r"(?<![\w.-])(\d*\.?\d+)(px|rem|em)\b", decl):
                scale = {"px": 1, "rem": 16, "em": _EM_PARENT_PX}[unit]
                px = float(num) * scale
                if px < 11 and not re.search(r"line-height|/\s*" + num, decl):
                    bad.append((str(path), decl.strip()))
    for path in sorted(APP.rglob("*.tsx")):
        rel = path.relative_to(APP).as_posix()
        if rel.endswith(".test.tsx") or rel in _TINY_TEXT_ALLOWED:
            continue
        source = path.read_text()
        for num in re.findall(r"fontSize\s*[=:]\s*[{\"']?\s*(\d*\.?\d+)", source):
            if float(num) < 11:
                bad.append((rel, f"fontSize {num}"))
    assert not bad, bad


# Rules allowed to stay ungated, with the reason. Empty: a tapped element on a
# phone keeps its :hover style until the next tap elsewhere.
_UNGATED_HOVER_ALLOWED: set[str] = set()


def test_hover_styles_wait_for_a_hovering_device():
    """`:hover` sticks after a tap on a touch screen, so every rule that uses it
    sits inside `@media (hover: hover)`."""
    bad = []
    for path, css in _stylesheets():
        stack: list[str] = []
        pos = 0
        for m in re.finditer(r"[{}]", css):
            if m.group() == "{":
                prelude = css[pos : m.start()].strip()
                if ":hover" in prelude and not any("hover: hover" in p for p in stack):
                    if prelude not in _UNGATED_HOVER_ALLOWED:
                        bad.append((str(path), " ".join(prelude.split())))
                stack.append(prelude)
            elif stack:
                stack.pop()
            pos = m.end()
    assert not bad, bad


# The SVG primitives themselves: they draw whatever frame a caller measured.
_CHART_PRIMITIVES = {"pages/ticker/plot.tsx"}


def test_charts_with_labels_draw_at_their_real_width():
    """A chart laid out in a fixed viewBox and scaled by CSS shrinks its text
    with it: an 11px axis label in a 760-unit frame prints at 5px on a phone.
    Any component that draws SVG text — or builds a ticker `frame()` — measures
    its container (`shell/useWidth`) so one unit is one pixel. Text-free
    sparklines may stretch."""
    for path in sorted(APP.rglob("*.tsx")):
        rel = path.relative_to(APP).as_posix()
        if rel.endswith(".test.tsx") or rel in _CHART_PRIMITIVES:
            continue
        source = path.read_text()
        draws_text = "<text" in source and "viewBox=" in source
        builds_frame = re.search(r"\bframe\(\{", source) is not None
        if draws_text or builds_frame:
            assert "useWidth(" in source, rel


def _contrast(fg: str, bg: str) -> float:
    def lum(hex_: str) -> float:
        rgb = [int(hex_.lstrip("#")[i : i + 2], 16) / 255 for i in (0, 2, 4)]
        lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]

    hi, lo = sorted((lum(fg), lum(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_and_focus_tokens_read_on_every_surface():
    """Captions sit on the page, on cards and on hovered rows, at 11-12px: the
    text steps clear WCAG AA (4.5:1) on all three, and the focus ring colour
    clears the 3:1 a non-text indicator needs."""
    from stocks.web import ds

    surfaces = (ds.SURFACE_PAGE, ds.SURFACE_CARD, ds.SURFACE_HOVER)
    for text in (ds.TEXT_PRIMARY, ds.TEXT_SECONDARY, ds.TEXT_MUTED):
        for surface in surfaces:
            assert _contrast(text, surface) >= 4.5, (text, surface)
    for surface in surfaces:
        assert _contrast(ds.BRAND_ACCENT, surface) >= 3, surface


def _rules(css: str):
    """(selector, body) for every innermost rule."""
    return re.findall(r"([^{}]+)\{([^{}]*)\}", css)


def test_faint_is_never_live_text():
    """TEXT_FAINT is under 4.5:1 on a card: it draws rules, dashes and
    disabled controls (exempt from contrast), never text someone reads."""
    bad = []
    for path, css in _stylesheets():
        for selector, body in _rules(css):
            if re.search(r"(?<![-\w])color\s*:\s*var\(--ag-text-faint", body):
                if ":disabled" not in selector:
                    bad.append((str(path), " ".join(selector.split())))
    assert not bad, bad


def test_focus_is_always_visible():
    """Every focused control shows a ring a keyboard user can find: one global
    `:focus-visible` fallback, and no component ring in BORDER_FOCUS or
    BRAND_CTA, which read at 1.6:1 and 2.7:1 on a card."""
    assert re.search(
        r":where\(:focus-visible\)\s*\{[^}]*"
        r"outline\s*:\s*2px solid var\(--ag-brand-accent\)",
        STYLES.read_text(),
    )
    bad = []
    for path, css in _stylesheets():
        for selector, body in _rules(css):
            if re.search(r"outline\s*:[^;]*var\(--ag-(border-focus|brand-cta)\)", body):
                bad.append((str(path), " ".join(selector.split())))
    assert not bad, bad


# Every scrim the app draws over the page. A new one goes here and into the
# lock rule in styles.css, or a swipe on it scrolls the page underneath.
_SCRIMS = [
    ".ag-panel",
    ".ag-tour-scrim",
    ".ag-fb-scrim",
    ".ag-jr-veil",
    ".pr-modal",
    ".ag-nav-scrim",
]


def test_overlays_hold_the_page_still():
    """While a dialog, sheet or covering chat is open the document does not
    scroll: one `:root:has(...)` rule names every scrim, plus the chat's
    "overlay" state, and keeps the scrollbar's gutter so nothing shifts."""
    css = re.sub(r"/\*.*?\*/", "", STYLES.read_text(), flags=re.S)
    lock = re.search(
        r":root:has\(([^)]*)\)\s*,\s*:root\[data-chat=\"overlay\"\]\s*\{([^}]*)\}", css
    )
    assert lock, "the scroll-lock rule is missing from styles.css"
    named = {s.strip() for s in lock.group(1).split(",")}
    assert set(_SCRIMS) <= named, set(_SCRIMS) - named
    assert re.search(r"overflow\s*:\s*hidden", lock.group(2))
    assert re.search(r"scrollbar-gutter\s*:\s*stable", lock.group(2))

    sources = "\n".join(p.read_text() for p in APP.rglob("*.tsx"))
    for scrim in _SCRIMS:
        assert f'"{scrim[1:]}"' in sources, f"{scrim} is no longer rendered"


def test_exits_stand_still_under_reduced_motion():
    """An overlay that animates out (`data-leaving`, shell/useSheet.ts) turns
    its transition off under reduced motion, in the same stylesheet."""
    for path, css in _stylesheets():
        if "[data-leaving]" not in css:
            continue
        at = css.find("prefers-reduced-motion")
        reduced = css[at:] if at >= 0 else ""
        assert re.search(r"transition\s*:\s*none", reduced), path


def test_edges_clear_a_phone_on_its_side():
    """In landscape a phone is wider than 640px and gets the desktop rail, with
    the notch at one side: the rail, the page's far edge and the chat panel
    pad themselves by the side insets."""
    css = STYLES.read_text()
    assert "safe-area-inset-left" in _block(css, ".ag-nav")
    assert "safe-area-inset-right" in _block(css, ".ag-main")
    chat = (APP / "chat/chat.css").read_text()
    panel = _block(chat, ".ag-chat-panel")
    for side in ("top", "right", "bottom"):
        assert f"safe-area-inset-{side}" in panel, side


def test_the_app_is_installable_and_finds_its_way_back():
    """A home-screen app: the document says it is dark, and with no browser
    toolbar the shell draws its own Back — only when launched standalone."""
    html = (APP.parent / "index.html").read_text()
    assert 'name="color-scheme" content="dark"' in html
    manifest = APP.parents[2] / "src/stocks/web/assets/manifest.webmanifest"
    assert manifest.is_file()

    css = re.sub(r"/\*.*?\*/", "", STYLES.read_text(), flags=re.S)
    assert re.search(r"display\s*:\s*none", _block(css, ".ag-back"))
    standalone = css[css.index("@media (display-mode: standalone)") :]
    assert ".ag-back" in standalone[: standalone.index("}") + 1]


def test_toasts_clear_the_tab_bar_and_hold_still_under_reduced_motion():
    """One toaster, lifted over the phone's tab bar, out of the chat drawer's
    way, 44px to press on touch, fading (never sliding) under reduced motion."""
    css = (APP / "ui/toast.css").read_text()
    # Offsets go through the `offset` props: sonner writes them inline on the
    # toaster, so set in the stylesheet they were silently overridden.
    toaster = (APP / "ui/Toaster.tsx").read_text()
    assert "offset={OFFSET}" in toaster and "mobileOffset={MOBILE_OFFSET}" in toaster
    assert toaster.count("var(--dock, 0px)") == 2
    assert "--toast-right" in toaster
    assert "--offset-" not in css
    assert "--toast-right" in (APP / "chat/chat.css").read_text()
    assert re.search(r"pointer: coarse\)[\s\S]*min-height: 44px", css)
    assert ":focus-visible" in css
    reduced = css[css.index("@media (prefers-reduced-motion: reduce)") :]
    assert "--y: translateY(0)" in reduced
    assert re.search(r"transition: opacity var\(--ag-dur-press\) linear", reduced)
    # No raw durations or easings in the skin.
    assert not re.search(r"\d+ms|cubic-bezier", css)


def _z(css: str, selector: str) -> int:
    match = re.search(rf"(?m)^\s*{re.escape(selector)}\s*\{{[^}}]*?z-index:\s*(\d+)", css)
    assert match, f"{selector} has no z-index"
    return int(match.group(1))


def test_pinned_page_bars_stay_under_menus():
    """A page's sticky tab strip sits after the phone's tab bar and inside the
    page, so at an equal z-index it painted over the bar's More sheet and over
    any popover hung from the page's header (seen on the ticker page and on
    the way to Profile). Pinned page bars keep a layer under both."""
    nav = _z((APP / "styles.css").read_text(), ".ag-nav")
    ticker = (APP / "pages/ticker/ticker.css").read_text()
    menus = [_z(ticker, ".tk-ai-menu"), _z(ticker, ".tk-more-panel")]
    for css_file in sorted((APP / "pages").rglob("*.css")):
        css = re.sub(r"/\*.*?\*/", "", css_file.read_text(), flags=re.S)
        for block in re.finditer(r"([^{}]+)\{([^{}]*position:\s*sticky[^{}]*)\}", css):
            z = re.search(r"z-index:\s*(\d+)", block.group(2))
            if z:
                where = f"{css_file.name} {block.group(1).strip()}"
                assert int(z.group(1)) < nav, f"{where} covers the phone tab bar"
                assert int(z.group(1)) < min(menus), f"{where} covers header menus"


def _px(value: str) -> float:
    """Sum the px and rem terms of a length (`calc(68px + 1rem + env(…))`)."""
    px = sum(float(n) for n in re.findall(r"(\d+(?:\.\d+)?)px", value))
    rem = sum(float(n) for n in re.findall(r"(\d+(?:\.\d+)?)rem", value))
    return px + rem * 16


def test_page_foot_clears_the_assistant_launcher():
    """On a desktop the launcher floats over the page's bottom-right corner:
    the page's foot is padded past it, so the last row of Positions (its
    P/L column at the right) can be scrolled out from under the button."""
    css = re.sub(r"/\*.*?\*/", "", STYLES.read_text(), flags=re.S)
    padding = re.search(r"padding\s*:\s*([^;]+);", _block(css, ".ag-main")).group(1)
    # top, right, bottom, left — the bottom term is the third.
    terms = re.findall(
        r"calc\([^()]*(?:\([^()]*\)[^()]*)*\)|max\([^()]*(?:\([^()]*\)[^()]*)*\)|\S+",
        padding,
    )
    assert len(terms) == 4, terms
    fab = _block((APP / "chat/chat.css").read_text(), ".ag-chat-fab")
    reach = _px(re.search(r"bottom\s*:\s*([^;]+);", fab).group(1)) + _px(
        re.search(r"height\s*:\s*([^;]+);", fab).group(1)
    )
    assert _px(terms[2]) > reach, (terms[2], reach)


def _at_blocks(css: str, prelude: str) -> list[tuple[int, str]]:
    """Every `@media`/`@container` block whose prelude is `prelude`, with where
    it starts, by brace matching (the rules inside nest one level)."""
    out = []
    for match in re.finditer(re.escape(prelude) + r"\s*\{", css):
        depth, i = 1, match.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(css[i], 0)
            i += 1
        out.append((match.start(), css[match.end() : i - 1]))
    return out


def _display(block: str, selector: str) -> str | None:
    rule = re.search(rf"(?m)^\s*{re.escape(selector)}\s*\{{([^}}]*)\}}", block)
    found = rule and re.search(r"display\s*:\s*([^;]+);", rule.group(1))
    return found.group(1).strip() if found else None


def test_import_on_a_phone_offers_a_button_and_counts_once():
    """A phone is both a coarse pointer and a narrow page. The narrow rule
    hides the desktop's browse button and the touch rule hides the icon and
    the drag line, so the touch rule must bring the button back, later in
    the sheet, or the drop zone is a list of formats with nothing to press.
    And where the short counter ("1 / 3 · Extracto") shows, the card's
    eyebrow drops its own "1 ·"."""
    css = re.sub(
        r"/\*.*?\*/", "", (APP / "pages/import/import.css").read_text(), flags=re.S
    )
    narrow = _at_blocks(css, "@container ag-main (max-width: 40rem)")
    (hides_at, narrow_rules), *_ = [
        b for b in narrow if _display(b[1], ".im-drop-btn") == "none"
    ]
    coarse = [
        b for b in _at_blocks(css, "@media (pointer: coarse)") if ".im-drop-btn" in b[1]
    ]
    assert coarse, "no touch rule for the drop zone's button"
    shows_at, coarse_rules = coarse[-1]
    assert _display(coarse_rules, ".im-drop-dnd") == "none"
    assert _display(coarse_rules, ".im-drop-btn") not in (None, "none")
    assert shows_at > hides_at, "the touch rule must come after the narrow one"
    assert _display(narrow_rules, ".im-steps-short") == "block"
    assert _display(narrow_rules, ".im-eyebrow-n") == "none"
    card = (APP / "pages/import/Card.tsx").read_text()
    assert 'className="im-eyebrow-n"' in card


def test_the_profile_form_keeps_its_buttons_in_reach():
    """The investor-profile nudge runs longer than a phone screen (UX-01): its
    Save and Not now stay pinned to the dialog's foot, not at the end of the
    scroll where a reader who only meant to dismiss it has to go looking."""
    css = (APP / "shell/shell.css").read_text()
    foot = _block(css, ".ag-pp > .ag-tour-foot")
    assert re.search(r"position:\s*sticky", foot)
    assert re.search(r"bottom:\s*-22px", foot), "flush with the dialog's 22px padding"
    assert re.search(r"background:\s*var\(--ag-surface-raised\)", foot)
