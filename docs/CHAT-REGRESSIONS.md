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
