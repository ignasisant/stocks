/**
 * "Analyse with AI", as one press and a short menu of angles.
 *
 * The press asks for the full analysis; the chevron beside it offers the
 * three questions a reader asks of a share most often after that — the bear
 * case, the latest results, how it fits the book. Each sends a one-line label
 * the thread keeps, and names the angle (`brief`) the server writes out in
 * full (`chat/brief.py`): the company's lenses, the reader's position, the
 * report dates, the answer's structure. Always in a new conversation — an
 * analysis of LEU is not a follow-up to the thread about CBRS on screen.
 * The last item is not about the share: it asks the assistant to draft the
 * reader's entry checklist (`chat/entry_builder.py`), which the page's
 * "N of M met" line reads, so it carries no brief.
 *
 * Only a share has angles: a fund, a coin or a money-market fund gets the
 * one press, still briefed by the server.
 *
 * Press and chevron are one pill split by a hairline, the header's only
 * prominent control, so it reads as one thing with a second door. The menu is
 * the pill's sibling, not its child: `.ag-ai` is its own stacking context.
 */

import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
} from "react";
import { Glyph } from "../../ui/Glyph";
import { askAssistant, tickerTopic, type Brief } from "../../shell/assistant";
import { useT } from "../../shell/i18n";

type Angle = Exclude<Brief, "full"> | "levels" | "entry";

const MORE: readonly Angle[] = ["bear", "earnings", "fit", "levels", "entry"];

/** The page's side gutter the menu keeps clear of (DS phone gutter). */
const GUTTER = 16;

export function AiAsk({
  ticker,
  name,
  prompt,
  angles,
}: {
  ticker: string;
  name: string;
  /** The full analysis's label, per kind (`layout.ts`'s `ai`). */
  prompt: string;
  /** Whether the chevron's menu is drawn (shares only). */
  angles: boolean;
}) {
  const t = useT();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const toggle = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const items = useRef<(HTMLButtonElement | null)[]>([]);

  const ask = (angle: Angle | "full") => {
    setOpen(false);
    if (angle === "entry") {
      askAssistant(t("ticker.ai_prompt_entry"), { topic: tickerTopic(ticker) });
      return;
    }
    const key = angle === "full" ? prompt : `ticker.ai_prompt_${angle}`;
    // Levels are the reader's own rules for this share (`set_criteria`), not
    // an analysis: no brief, the assistant proposes them to save.
    askAssistant(t(key, { ticker, name }), {
      brief: angle === "levels" ? undefined : angle,
      topic: tickerTopic(ticker),
    });
  };

  useEffect(() => {
    if (!open) return;
    // Pointerdown, not click, so an item's own handler still runs first.
    const away = (event: PointerEvent) => {
      if (!box.current?.contains(event.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    items.current[0]?.focus();
    return () => document.removeEventListener("pointerdown", away);
  }, [open]);

  // The header wraps, so the group can sit anywhere along a phone's row: the
  // menu hangs from the group's right edge, then slides back inside the
  // viewport. Measured from the group and the menu's width, not the menu's
  // own box, which `ag-pop-in` is still scaling on this frame.
  useLayoutEffect(() => {
    const el = menu.current;
    if (!open || !el || !box.current) return;
    const group = box.current.getBoundingClientRect();
    const room = document.documentElement.clientWidth;
    const width = el.offsetWidth;
    const left = Math.max(GUTTER, Math.min(group.right - width, room - GUTTER - width));
    el.style.left = `${left - group.left}px`;
    el.style.right = "auto";
  }, [open]);

  const walk = (event: KeyboardEvent) => {
    const list = items.current.filter(Boolean) as HTMLButtonElement[];
    const at = list.indexOf(document.activeElement as HTMLButtonElement);
    const next =
      event.key === "ArrowDown"
        ? (at + 1) % list.length
        : event.key === "ArrowUp"
          ? (at - 1 + list.length) % list.length
          : event.key === "Home"
            ? 0
            : event.key === "End"
              ? list.length - 1
              : null;
    if (event.key === "Escape" || event.key === "Tab") {
      setOpen(false);
      if (event.key === "Escape") {
        event.preventDefault();
        toggle.current?.focus();
      }
      return;
    }
    if (next === null) return;
    event.preventDefault();
    list[next]?.focus();
  };

  return (
    <div className="tk-ai-group" ref={box}>
      <div className={angles ? "ag-ai tk-ai-pill tk-ai-split" : "ag-ai tk-ai-pill"}>
        <button
          type="button"
          className="tk-ai"
          title={t("ticker.ai_analyze_help", { ticker })}
          onClick={() => ask("full")}
        >
          <Glyph name="spark" size={16} />
          <span>{t("ticker.ai_analyze")}</span>
        </button>
        {angles ? (
          <button
            ref={toggle}
            type="button"
            className="tk-ai-more"
            aria-haspopup="menu"
            aria-expanded={open}
            aria-label={t("ticker.ai_more")}
            title={t("ticker.ai_more")}
            onClick={() => setOpen((was) => !was)}
          >
            <span className="tk-ai-chevron" aria-hidden="true" />
          </button>
        ) : null}
      </div>
      {angles && open ? (
        <div
          ref={menu}
          className="tk-ai-menu"
          role="menu"
          aria-label={t("ticker.ai_more")}
          onKeyDown={walk}
        >
          {MORE.map((angle, n) => (
            <button
              key={angle}
              ref={(el) => {
                items.current[n] = el;
              }}
              type="button"
              role="menuitem"
              className="tk-ai-item"
              onClick={() => ask(angle)}
            >
              <span className="tk-ai-item-label">{t(`ticker.ai_angle_${angle}`)}</span>
              <span className="tk-ai-item-hint">
                {t(`ticker.ai_angle_${angle}_hint`)}
              </span>
            </button>
          ))}
        </div>
      ) : null}
    </div>
  );
}
