---
name: update-tutorial
description: "Update the in-app guided tour and \"what's new\" (stocks.web.onboarding) after shipping a feature, and decide whether it rates a \"what's new\" card at all or only a line of step copy. Use whenever a user-visible feature is added, renamed, moved, gated or removed — a new page, a new tab, a new setting, a new importer, a new jurisdiction — or when the user asks to announce a release, refresh the tutorial, or add a step. Triggers: onboarding, tutorial, tour, guided tour, what's new, changelog, release notes, announce, RELEASES, tour.json, new feature."
---

# Updating the tutorial

The app carries its own onboarding: a modal that walks an account through the
features, plus a "what's new" list per release. Both read one registry, so a
shipped feature that nobody adds here is a feature no user is told about.

Everything lives in three places:

| What | Where |
|---|---|
| Step registry + release data | [src/stocks/web/onboarding.py](../../../src/stocks/web/onboarding.py) |
| Copy, English (source) | [src/stocks/web/locales/en/tour.json](../../../src/stocks/web/locales/en/tour.json) |
| Copy, Spanish | [src/stocks/web/locales/es/tour.json](../../../src/stocks/web/locales/es/tour.json) |
| Full feature description (chat knowledge) | [src/stocks/web/knowledge/app-features.md](../../../src/stocks/web/knowledge/app-features.md) |

Read `onboarding.py`'s module docstring before editing it — the modal's
lifecycle has three non-obvious constraints (one dialog per run, navigation
closes it, a dialog is a fragment) and the code is shaped by them.

## Step 1 — decide what the change is

The "what's new" modal interrupts someone who opened the app to look at their
portfolio, so most work does not belong in it. Take the first line that
matches and stop:

- **Somewhere new to go** — a new section, page or tab → it needs a `Step`,
  and a release item pointing at that step.
- **A screen rebuilt under the user** (a page redesigned, a flow moved, a
  panel reorganised) → no new step, but it does need a release item: what
  they knew has changed shape.
- **A capability they did not have at all**, reached from a screen that
  already has a step → a sentence in that step's section of
  `knowledge/app-features.md` (and its `_body` only if it is now the main
  thing), plus a release item pointing at the existing step. Do **not** add a second step for it.
- **One more of a kind that already ships** — another broker in the importer,
  another jurisdiction in the tax engine, another chat skill, another column
  or field → a sentence in the step's section of `knowledge/app-features.md`
  and stop. **No release item.** This
  is the line that quietly turns the registry into a changelog.
- **Smaller, faster, more accurate, or simply fixed** → nothing here, however
  much work it was. The user did not lose anything they had to be told about.
- **Something with no user-visible surface** (an internal refactor, a perf
  fix, an infrastructure change) → nothing here either.
- **A feature that was removed or renamed** → delete or rename its step *and*
  its copy in every locale. A test fails on orphaned copy, which is the point.

The test for a card: can its title name something the reader can now go and
do, with a button that lands them where they do it? If the honest title is
"X now also supports Y", it is a sentence in `app-features.md` under the step
that already covers X.

## Step 2 — add or edit the step

Append to `STEPS` in the order the *user's work* flows, not the order of the
nav: get the ledger in, read what it derives, then market tools, then the
things that run without you (assistant, notifications), then settings.

```python
    Step(
        id="my_feature",              # also the copy key prefix: tour.my_feature_*
        icon="rocket_launch",         # Material Symbols ligature, no colons
        page="thing",                 # URL path the shell serves ("" is Home);
                                      # omit for an in-page target (the chat drawer)
        query={"tab": "slug"},        # lands with ?tab=slug (Portfolio tabs)
        session={"profile_tab": "x"}, # client state seeded on arrival
        gated=True,                   # target needs a signed-in account
        done=lambda prefs: bool(prefs.get("my_pref")),  # "is it switched on?"
    ),
```

Rules that matter:

- `page` must be a path the React shell serves — one of
  `navigation.SHELL_PATHS` (`portfolio`, `profile`, `sector`…), with `""` for
  Home. A test checks it. A new page means a new `Destination` in
  `navigation.py` and a route in the shell first.
- Set `gated=True` whenever the target needs a signed-in account (its API
  routes refuse a guest). Guests then read the step with a disabled button
  and a sign-in hint instead of being dropped on a login wall.
- `done` is only for a capability the account switches **on** (a key, a link,
  a setting, an import). A page is not a capability — leave `done=None`.
- A feature that can be absent for a whole deploy (credentials missing, an
  allowlist) needs a visibility gate in `visible_steps()`, the way the bank
  step does. Do not ship a step that leads to a page that isn't in the nav.
- If the capability is one of the four the Home setup card shows, wire it
  through `setup_state()` rather than computing it twice.
- `core=True` is the section guide: what the tour walks when it is simply
  started, one stop per entry of the menu (`navigation.DESTINATIONS`) plus
  the assistant. Set it only on the stop of a **new menu section** — a test
  fails when a section has no core stop, or two. A tab or a capability
  inside a section leaves `core` off, sits after its section's stop in
  `STEPS`, and is reached from its "what's new" card and `?tour=<id>`.
- A guide stop can point at the very thing it explains: put
  `data-tour="<step id>"` on one compact element of that step's page (the
  import drop zone, the review verdict bar). While walking the guide, the shell
  dims the page and rings that element (`shell/Spotlight.tsx`); a stop whose page
  carries none, or whose element is taller than ~60% of the screen (45% on a
  phone), keeps the plain card. No registry field: the attribute *is* the
  anchor. Pick small elements, never a whole section.
- A newcomer (no book yet, or the guide still on offer) is dealt no "what's
  new" cards at all (`onboarding.newcomer`); they get the guide instead.

## Step 3 — announce it in the release registry

Versions are date-based `YYYY.MM` and have nothing to do with
`pyproject.toml` — the tour's "new" means "new to look at". Append a
`Release` (oldest first; `CURRENT_VERSION` is derived from the last one), or
add a `News` item to the newest entry if it has not shipped yet.

```python
    Release(
        version="2026.10",
        date="2026-10",
        items=(
            News(slug="myfeature",        # copy-key suffix, unique per release
                 icon="rocket_launch",    # Material Symbols ligature, no colons
                 step="my_feature"),      # the step that explains it, or omit
        ),
    ),
```

One `News` is one card: the modal pages through the unseen ones a feature at
a time, newest release first, and deals at most `NEWS_MAX` (3) per visit:
closing it stamps the account current, so a card past the newest three is
never seen by anyone who was away that long. Two things that both cleared Step 1 are two
items — but a release is a handful of cards, not a list of the month's work.
If you are writing the fifth, re-read Step 1: several of them are almost
certainly `_body` edits on steps that already exist.

- `slug` is half the copy key (`tour.news_<version with dots as underscores>_<slug>_title`
  / `_body`), so it must be unique inside its release. A test enforces both.
- `step` must exist in `STEPS`; the card's button hands the reader to that
  step, which is what makes the announcement actionable. Omit it only for
  something with no tour stop of its own — a card with a `step` that this
  deploy filters out of `visible_steps()` is dropped from the list entirely,
  announcement and all.
- `icon` sits next to the title. Reuse the step's icon unless the feature is
  narrower than the step.

Appending a new version means every account that had already caught up sees
"what's new" on its next session, once: every way out of the modal stamps
`tour_seen_version`. Do not add a version for a change with no card worth
reading.

## Step 4 — write the copy, both languages

For each new step, in **both** `en/tour.json` and `es/tour.json`:

- `tour.<id>_title` — a short noun phrase, sentence case.
- `tour.<id>_body` — **two short sentences, 220 characters at most**: what
  it is and the one thing to do there. Long copy bores the reader; it is a
  popover on the way to the page, not the manual. At most two `**bold**`
  (the labels they will click). No marketing. `test_tour_steps_are_short`
  enforces the cap.
- The full description — every sub-feature, the *why*, the constraints — goes
  in that step's `##` section of `src/stocks/web/knowledge/app-features.md`
  (English), which the chat searches. Keep both in step: a new capability is a
  sentence there, and only reaches the step's `_body` if it is the main thing.
- `tour.<id>_cta` — optional, overrides the generic "take me there"
  ("Open Import", "Turn on notifications"). Skip it and the generic label is used.

For each `News` item, in both catalogs:

- `tour.news_<version>_<slug>_title` — the feature's name, sentence case, no
  trailing period. It is the card's heading, not a sentence.
- `tour.news_<version>_<slug>_body` — **one short sentence, 120 characters
  at most**: what the reader can now go and do. The how, the caveats and the
  sub-features belong in the step's `_body`, not the card. At most one
  `**bold**`. `test_news_cards_are_short` enforces the caps (title ≤ 40).

Keep the two catalogs in the same key order, and keep placeholders identical
between languages — `tests/test_i18n_parity.py` fails on a mismatch. Write
copy that matches what the code actually does; check the feature's own module
docstring rather than guessing (the app's docstrings are unusually specific,
and the tour's credibility is that its claims are true).

## Step 5 — verify

```bash
uv run pytest tests/test_onboarding.py tests/test_i18n_parity.py -q
uv run ruff check src/stocks/web/onboarding.py
```

`tests/test_onboarding.py` is the guard rail for everything above: unique
ids, page modules that exist, releases naming real steps, copy present in
every language, and no copy left behind for a step that is gone. If a new
step needs a new kind of check (a gate, a `done` that reads a file), add the
test with it.

Then look at it: `uv run stocks dashboard`, and open `?tour=<step id>` to land
straight on the new step (`?tour=1` starts from the top). A step whose body
does not match what the page shows is worse than no step.

## Page walks are not announcements

A page with something to *do* on it (Mi plan: three tabs, an AI draft, rules)
can walk its reader through itself on the first visit: the page dims and one
part is ringed at a time (`shell/PageTour.tsx`, steps in `shell/pageTours.ts`,
the page list in `onboarding.PAGE_TOURS`). It is help, never news: adding or
changing one is **no** `News` item and no `Step`.

- Two to four steps, one per thing the reader can do, not per thing the page
  shows. Mark each target with `data-walk="<anchor>"` (or `<Card walk>`).
- Copy `tour.walk_<page>_<id>_h` (≤40) and `_b` (≤150) in every locale.
- A tab with a screen of its own gets its own walk, keyed `page:tab`
  (`review:journal`), owed the first time that tab opens; copy keys swap the
  colon for `_`. The page's walk then covers its other tabs.
- Add the slug to `onboarding.PAGE_TOURS` and to `PAGE_TOURS` in the
  frontend; `tests/test_page_walks.py` fails when they, the copy or the
  anchors disagree. A page can also carry `<WalkButton page>` in its header.
