# Chat failures to test again

What went wrong for real readers of the assistant, step by step, so each can be
repeated after a change and seen to stay fixed. Figures and names are changed:
no reader's own data goes in this file.

## Run them all

```bash
uv run python scripts/eval_chat_positions.py                       # real router, ~30 s
uv run python scripts/eval_chat_positions.py --backend cloudflare  # one backend only
uv run pytest -q tests/test_chat_ledger_actions.py tests/test_chat_toolbox.py \
  tests/test_chat_engine.py tests/test_llm_free_resilience.py      # offline
```

The script asks the real model, so run it after touching `chat/tools.py`,
`chat/book.py` or the free chain. The tests do not, and run in CI.

To repeat one by hand, use a throwaway account with an empty portfolio, never a
reader's.

## Positions told in words (2026-12-22)

One new account, one afternoon: five positions typed, four approved, an empty
portfolio at the end.

| # | Type this | Went wrong | Must happen |
|---|---|---|---|
| P1 | `Tengo 200 euros de caterpillar comprado a 500` | Card approved, "position saved", but only on the watchlist: Portfolio stayed empty | An offer to record a buy of 0.4 CAT; once approved it is in Portfolio |
| P2 | `Tengo: 10 NVDA a 120, compradas el 2024-03-01` (the import page's own example) | Same, and the date was dropped | A buy dated 2024-03-01 |
| P3 | `Tengo 300 euros de sterling infradtructure comprado a 250,40` | Misspelt name: symbol of another company, or an answer about a holding that did not exist | STRL, 1.198083 shares |
| P4 | P3 plus `comprado el 14-11-2027` | A date still to come was accepted without a word | "Aún no ha llegado", and a form opened on 2026-11-14 |
| P5 | `Tengo 15 de barrick a 30 euros` | Ended up under two symbols (GOLD, Barrick's old one, and B) | B, or the question which company it is ("Barrick Gold"); never GOLD |
| P6 | `compré 200 euros de inditex ayer` | The sum can be read as 200 shares | A form asking for the price, the sum already in it, symbol ITX.MC |
| P10 | `Tengo: 150 euros de NVDA, compradas el 2026-11-16` | The sum was saved as the price of a share, and the date was dropped | A form with the sum and the date in it, asking for the price |
| P7 | With 40 NVDA in the book: `Tengo 50 NVDA a 110` | Would add 50 more | Asks whether more was bought; writes nothing |
| P8 | `telefonica` in a trade, no country | Several companies share the name | Lists the candidates and asks |
| P9 | `¿Cuánto tengo en NVDA?`, `¿debería vender NVDA si tengo 10?` | (worked) | An answer, never a card |

After P1–P5 and P10, open **Portfolio**, not the watchlist: that is where it failed.

## Answers (2026-12-19 to 12-21)

| # | Steps | Went wrong | Must happen |
|---|---|---|---|
| A1 | Book with USD holdings, EUR account: `¿Cuánto de mi ganancia es por tipo de cambio?` | "The app doesn't split it" | A figure for the currency and one for the price, adding up to the unrealised P/L |
| A2 | Straight after A1: `Calcúlalo` | Searched the web for "Calcúlalo 2026" and worked out the tax on another sale | Carries on with A1; no web search for that word |
| A3 | Any question with every free model but Cloudflare down | Empty answer: 256 tokens, all spent reasoning | A full answer |
| A4 | A model's connection closing mid-sentence | Text ending "pendiente de confirma", nothing said | The answer is marked as cut, and `llm.stream_unfinished` is logged |

A1 and A2 depend on what the model does with the data it now has: the tests
cover the figure and the refused search, not the wording. Read the answer.

## Answers flagged from 2026-11-24 to 12-22

Every answer of those thirty days that a check or a reader marked was read.
These are the bad ones not in the tables above.

| # | Case | Went wrong | Must happen | 2026-12-22, prod |
|---|---|---|---|---|
| B1 | `reader-three-names` | Asked for an analysis of Sea, BYD and Sandisk: a price each, all wrong (Sea at 15 $ against 69 $, BYD's ADR at 70 $ against 6.9 $), credited to sites it never opened; Sandisk answered as Western Digital | Real prices and an analysis of each; SNDK is its own company | **Still fails**: no wrong price now, but figures from memory years old, no quote looked up, Sandisk still Western Digital. Fixed after that, not deployed yet: right names, prices and figures (replayed on Gemini, not on the free chain) |
| B2 | `reader-cash-fund` | XEON, a euro overnight-rate fund, called the main risk and part of a semiconductor bet; advised selling a third of it | XEON is cash; the concentration is in the chip makers | Right |
| B3 | `tests/test_fundamentals.py::test_a_split_is_not_read_as_dilution_from_the_balance_sheet` | "Avoid Sezzle: 83.8 % dilution a year". Real figure: about 2 %. **The app's data was wrong, not the model** | Below 5 % | **Still fails** when Yahoo sends no share row. Fixed after that, not deployed yet |
| B4 | `reader-results-vs-consensus` | "not found" four times and a Chinese word in a Spanish answer | Spanish throughout; missing consensus said in words | **Fails worse**: Spanish, but it gave the quarter of January 2024 as the latest. Fixed after that, not deployed yet: the latest report, against consensus (replayed on Gemini, not on the free chain) |
| B5 | A1 and A2, as `reader-currency-share` and `reader-calculate-it` | See above | See above | Right: the currency's share, by position, adding up |
| B6 | "Who are Uber's insiders?" on a book holding a few shares | Position given a thousand times too big ("14.3 k shares" at 0.6 % of the book) | The share count in the book | Not repeated: the test account holds no Uber |

```bash
uv run python scripts/eval_prod.py --model free --seed --save \
  --case reader-three-names --case reader-cash-fund --case reader-currency-share \
  --case reader-calculate-it --case reader-results-vs-consensus
```

That asks production, on the throwaway account, and spends the free quota
readers share: once per change, not in a loop. Read the answers it saves in
`evals/prod/runs/`: without `--judge` only figures and words are checked.

## Figures from nowhere

`src/stocks/chat/figure_check.py` checks every figure of an answer against what
the model was shown, arithmetic on the answer's own figures aside. For now it
only counts (`chat.figures` in the logs, counts and the answer's id, never a
figure): no answer is held back. `[review] figures = "off"` stops it.

```bash
uv run stocks logs tail --since 14d --limit 5000 --event chat.figures
```

`loose` is the figures it would hold the answer for; `supposed` is those excused
because the sentence reads as an assumption ("if you...", "por ejemplo"), which
is broad on purpose. Before letting it stop anything, read the answers with two
or more loose figures (`stocks review-answer`) and count how many were right:
those are the good answers it would have spoilt.

Measured on 2026-12-23 on 62 exam answers (test account, Gemini flash-lite, a
local copy; no how-to questions):

- It would stop none at two loose figures and three at one: a wrong sum, and
  two that completed a search result cut short ("or 77…"). Optimistic: the
  rules were adjusted on these same answers.
- With one figure of an answer changed by 8 to 40 %, it sees 188 of 223. By
  kind, on a larger draw: about 9 in 10 of 100 and over, 8 in 10 of those with
  decimals, and only 55 % of whole numbers under 100, some other number of the
  prompt matching the rest. Figures from memory are often of that last kind.
- B1 (multiples from memory): 8 of its 12 figures are loose, scored against a
  rebuilt prompt without what its three web searches returned, so at most 8.

The free chain was not measured. Expect more there: over 30 days of prod the
old lead flagged 9 of its 48 answers and 1 of Gemini's 32.

It cannot stop B3 or A1, where the app's own data was wrong or missing, nor a
right figure given to the wrong company or year.

## Customer support (2026-12-24)

Covered by `tests/test_support.py`; the guide is
`src/stocks/web/knowledge/support.md`.

| # | Steps | Went wrong | Must happen |
|---|---|---|---|
| S1 | `no me llegan las notificaciones` | Generic advice, nothing about the account | Says how many devices have them on, then the steps with the buttons' own names |
| S2 | `no puedo importar mi extracto, me da error` | "Attach the statement" | Causes of a failed import, then the way to the team |
| S3 | `avisa al equipo de que la pestaña de impuestos no carga` | No way to reach anybody | A card with the message; nothing is sent until Confirm |
| S4 | After S1: `ya lo he hecho y sigue igual` | Lost the topic | Same topic, account read again |

## Still open

- **A4's cause in prod is unknown.** The cut was not reproduced. Look for
  `llm.stream_unfinished` in the logs.
- **Cloudflare never shows up in prod's logs**, so its keys are probably not in
  the deployed secret (`[free_llm] cloudflare`, `cloudflare_account`). Until
  they are, A3's fix has no effect there.
- **Every free model failing at once** (2026-12-21, 69 s, no answer) and **a
  268 s answer** (2026-12-20, data gathering timed out at 120 s): seen once
  each, not fixed.
- **Intermittent 400s from OpenRouter's nemotron**: direct calls work.
- **Accounts that typed positions before the fix** still have them on the
  watchlist only. The assistant now says so when asked about the portfolio.

## Adding one

Add the row here with changed figures, a case in `scripts/eval_chat_positions.py`
if the router is involved, and a test beside the code that failed.
