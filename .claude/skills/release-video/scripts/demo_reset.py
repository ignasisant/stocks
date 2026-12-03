"""
Reset the throwaway demo account before a take, inside the app's own environment.

Run from the app repo with `uv run python demo_reset.py <demo_email> [--lang es|en] [--probe]` (the recorder
does this for every `record` on an environment with `demo_email`). It:

- gives the chat one real, empty thread. An absent or empty chat.json makes the app invent a
  new random thread id on every read, so the drawer sends to a thread the server never
  listed and the turn fails with `chat.api_error` (POST /chat/runs 404);
- gives every held name exit rules, a buy zone and a thesis, so the Diario reads as a book in use,
  not an empty state (`seed_rules`; stops sit ~25 % under the price: a stop further than 1.5x away
  is flagged 'drift' (Toca revisar); the buy zone ~12 % under it, so no "Sin zona de compra");
- closes the chat drawer (`chat_panel_open: false`) so every take starts on the bare page;
- with `--probe`, asks the AI the demo question once and reports how long it took, so a slow
  or failing provider is found before a take, not in the clip.

Only `@example.com` accounts: never the owner, never a real user.
"""

import sys
import time

from stocks import accounts
from stocks.chat import conversations

GUARD = '@example.com'


def main() -> None:
    """
    Reset the demo account named on the command line.

    :return: None
    """
    email = sys.argv[1].strip().lower()
    if not email.endswith(GUARD):
        sys.exit(f'demo_reset: {email} is not a {GUARD} demo account')
    paths = accounts.paths_for(email)
    paths.root.mkdir(parents=True, exist_ok=True)
    conversations.save_book(conversations._empty_book(), paths.chat)
    conversations.new_conversation(paths.chat)
    seed_rules(paths, _arg('--lang') or 'es')
    if paths.prefs.exists():
        accounts.update_prefs(paths.prefs, {'chat_panel_open': False})
    print(f'demo_reset: {paths.root.name} chat cleared, drawer closed')
    if '--probe' in sys.argv:
        probe(paths)


def _arg(flag: str) -> str | None:
    """
    The value after a command-line flag, or None.

    :param flag: str, e.g. '--lang'
    :return: str | None, its value
    """
    i = sys.argv.index(flag) + 1 if flag in sys.argv else 0
    return sys.argv[i] if 0 < i < len(sys.argv) and not sys.argv[i].startswith('--') else None


RULES = {
    'AAPL': (270, 'Servicios y recompra sostienen el margen'),
    'MSFT': (370, 'Azure sigue creciendo por encima del 25 %'),
    'TSLA': (300, 'Margen automotriz estable y energía creciendo'),
    'GOOGL': (205, 'Search resiste y Cloud gana margen'),
    'NVDA': (112, 'Los hiperescaladores siguen subiendo el capex en IA'),
    'META': (470, 'Publicidad crece con inversión en IA controlada'),
    'NOW': (70, 'Renovaciones por encima del 98 % y alza de precios'),
}
# The theses are on screen: an English video seeds them in English (its own demo account).
THESES_EN = {
    'AAPL': 'Services and buybacks hold the margin',
    'MSFT': 'Azure keeps growing above 25%',
    'TSLA': 'Auto margin stable and energy growing',
    'GOOGL': 'Search holds and Cloud gains margin',
    'NVDA': 'Hyperscalers keep raising AI capex',
    'META': 'Ads grow with AI spending under control',
    'NOW': 'Renewals above 98% and price increases',
}


def seed_rules(paths, lang: str = 'es') -> None:
    """
    Give each held name a price stop, a drawdown stop, a buy zone and a thesis rule (idempotent).

    :param paths: accounts.UserPaths, demo account paths
    :param lang: str, 'es' or 'en': the language the theses are written in
    :return: None
    """
    from datetime import date

    from stocks.chat import journal

    for code, (stop, thesis) in RULES.items():
        thesis = THESES_EN[code] if lang == 'en' else thesis
        journal.add_criteria(
            paths.journal,
            code,
            [
                {'rule': 'below', 'level': stop},
                {'rule': 'drawdown_high', 'level': 40},
                # stop ≈ 0.75 x price, so this is ≈ 12 % under it: armed, not met.
                {'rule': 'buy_below', 'level': round(stop * 1.17)},
                {'rule': 'thesis', 'pillars': [thesis]},
            ],
            date.today(),
            thesis,
        )


def probe(paths) -> None:
    """
    Ask the AI one demo question and report the time and provider error, if any.

    :param paths: accounts.UserPaths, demo account paths
    :return: None
    """
    from stocks.chat import engine

    question = _arg('--probe') or '¿Qué posición debería vigilar más y por qué?'
    t = time.time()
    r = engine.answer(
        prefs=accounts.load_prefs(paths.prefs),
        prefs_path=paths.prefs,
        chat_path=paths.chat,
        watchlist=paths.watchlist,
        db=paths.db,
        message=question,
        lang=_arg('--lang') or 'es',
        timeout_s=120,
    )
    secs = round(time.time() - t, 1)
    print(f'demo_reset: probe {secs}s error={r.error}')
    print((getattr(r, 'text', '') or '')[:600])
    # The probe's turn must not be on camera: start the take on a clean thread again.
    conversations.save_book(conversations._empty_book(), paths.chat)
    conversations.new_conversation(paths.chat)
    if r.error or secs > 40:
        sys.exit(f'demo_reset: AI too slow or failing ({secs}s, {r.error}); fix the provider before recording')


if __name__ == '__main__':
    main()
