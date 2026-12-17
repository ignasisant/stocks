/**
 * The tiers, which are the safety property and not a presentation choice.
 *
 * `importable` is what a commit writes, less the rows the book already holds:
 * those sit in a tier of their own and stay out unless the reader ticks them
 * in — two identical fills on one day are two movements, and only the reader
 * can tell that from a statement read twice. `rejected` failed validation
 * and is never committed — quarantined, and the reader has to fix it in the
 * export or add it by hand. `skipped` is what the parser leaves out by design:
 * cash movements, fees, tax corrections.
 *
 * What a reader has to act on is shown in full: rejected, warned, duplicates
 * and the parser's skips. A client that reported only counts would have hidden
 * it, which is the whole reason a bad export cannot corrupt a cost basis here
 * quietly. The clean rows are the one list that needs no action, so it sits
 * folded under the summary and the money it moves; the jump chip and the bar
 * open it, and the model's reading keeps its ticker check outside the fold.
 *
 * Warned rows appear twice on purpose: once among the rows that will be
 * written, and again with their warning spelled out, because a warning nobody
 * reads is a warning that did not happen.
 *
 * The order is the reader's, not the pipeline's: the summary and a chip per
 * tier that jumps to it, the commit (`children`) pinned under them, then what
 * needs acting on — rejected and warned, each in its own tint — and only then
 * the full list. A button or a rejection at the foot of hundreds of rows is
 * one nobody scrolls to.
 *
 * What is shown, and handed to the commit, is the preview as the reader
 * corrected it (`fixes.ts`): a ticker the model named wrongly is put right
 * here, on the rows, and the tiers follow.
 */

import { useEffect, useState } from "react";
import type { ReactNode } from "react";
import { useT } from "../../shell/i18n";
import { written } from "./api";
import type { Platform, Preview } from "./api";
import { Eyebrow, jump } from "./Card";
import { answered, changes, corrected } from "./fixes";
import type { Fix } from "./fixes";
import { Glyph } from "./Glyph";
import type { GlyphName } from "./Glyph";
import { fixesOf, keepFixes } from "./kept";
import { SkippedGroups } from "./Skipped";
import { Money } from "./Money";
import { RowTable } from "./Tables";
import { barSegments, moneyOf } from "./tally";
import { useVocabulary } from "./text";
import { Doubted, Wrong } from "./Tickers";
import { Unlisted } from "./Venues";

type Tone = "bad" | "warn" | "ok" | "skip";

const GLYPH: Record<Tone, GlyphName> = {
  bad: "bad",
  warn: "warn",
  ok: "ok",
  skip: "down",
};

export function Tiers({
  preview: read,
  picked,
  onVenue,
  children,
}: {
  preview: Preview;
  /** The platform the reader chose, which was only tried first. */
  picked?: Platform;
  /** A code was placed on a line: the preview is stale. */
  onVenue: () => void;
  /** The commit, told whether the duplicates were opted in and handed the
   *  preview as the reader corrected it, which is what it writes. */
  children?: (keep: boolean, shown: Preview) => ReactNode;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const [keep, setKeep] = useState(false);
  // The reader's word on the tickers, kept for a reader who follows a link
  // and comes back, and for the preview a venue pick asks again.
  const reading = `${read.digest}:${read.platform}`;
  const [fixes, setFixes] = useState<Fix[]>(() => fixesOf(reading));
  useEffect(() => keepFixes(reading, fixes), [reading, fixes]);
  const answer = (fix: Fix) => setFixes((prior) => answered(prior, fix));
  const preview = corrected(read, fixes);
  const changed = changes(fixes);
  const dupes = preview.importable.filter((row) => row.duplicate);
  const going = written(preview, keep);
  // Skipped rows a reader has to finish by hand (a return of capital, a split
  // whose ratio could not be derived) are not "left out by design".
  const manual = preview.skipped.filter((row) => row.manual === true).length;
  // The skipped rows sit folded unless one needs a hand, so the chip that
  // jumps to them opens them too.
  const [skippedOpen, setSkippedOpen] = useState(manual > 0);
  // The clean rows are folded: nothing in them asks for a decision.
  const [rowsOpen, setRowsOpen] = useState(false);
  const warned = going.filter((row) =>
    row.issues.some((issue) => issue.severity === "warning"),
  );
  // What the batch moves, over the rows the commit is about to write.
  const money = preview.base ? moneyOf(going) : null;
  const rejected = preview.rejected.length;
  const skipped = preview.skipped.length;
  const unlisted = preview.unlisted ?? [];
  const doubted = preview.doubted ?? [];
  // Who read the file, said only when it is not who the reader asked: the
  // model reads first, and a reader who picked Revolut and got the model's
  // reading — or Trading 212's — has to know whose rows these are.
  const readBy =
    preview.platform === "llm"
      ? t("import.read_by_model")
      : picked && preview.platform && preview.platform !== picked.key
        ? t("import.read_as", { label: preview.label, picked: picked.label })
        : null;
  const notes = [
    readBy,
    preview.kind === "positions" ? t("import.read_positions") : null,
    preview.unavailable ? t("import.read_model_off") : null,
  ].filter((note): note is string => note !== null);

  const all: { id: string; tone: Tone; label: string; n: number }[] = [
    { id: "im-rejected", tone: "bad", label: t("import.tier_rejected"), n: rejected },
    { id: "im-warned", tone: "warn", label: t("import.tier_warned"), n: warned.length },
    {
      id: "im-importable",
      tone: "ok",
      label: t("import.tier_importable"),
      n: going.length,
    },
    {
      id: "im-duplicates",
      tone: "skip",
      label: t("import.tier_duplicates"),
      n: dupes.length,
    },
    { id: "im-skipped", tone: "skip", label: t("import.tier_skipped"), n: skipped },
  ];
  const tiers = all.filter((tier) => tier.n > 0);
  const segments = barSegments(
    {
      importable: going.length,
      warned: warned.length,
      rejected,
      duplicates: dupes.length,
      skipped,
    },
    {
      importable: t("import.tier_importable"),
      warned: t("import.tier_warned"),
      rejected: t("import.tier_rejected"),
      duplicates: t("import.tier_duplicates"),
      skipped: t("import.tier_skipped"),
    },
  );

  const go = (id: string) => {
    if (id === "im-skipped") setSkippedOpen(true);
    if (id === "im-importable") setRowsOpen(true);
    jump(id);
  };

  return (
    <section aria-labelledby="im-review-title" className="im-card im-review">
      <header className="im-review-head">
        <h2 className="im-review-title" id="im-review-title">
          <Eyebrow n={2}>{t("import.review")}</Eyebrow>
          <span className="im-review-sum">
            {vocab.tn("import.sum_importable", going.length)}
            {warned.length > 0 && (
              <>
                {" "}
                <span className="im-tone-warn">
                  {vocab.tn("import.sum_warned", warned.length)}
                </span>
              </>
            )}
            {", "}
            <span className={rejected > 0 ? "im-tone-bad" : undefined}>
              {vocab.tn("import.sum_rejected", rejected)}
            </span>
            {dupes.length > 0 && (
              <>
                {", "}
                {vocab.tn("import.sum_duplicates", dupes.length)}
              </>
            )}
            {", "}
            {vocab.tn("import.sum_skipped", skipped)}
          </span>
        </h2>
        {money && preview.base && <Money base={preview.base} figures={money} />}
        {notes.map((note) => (
          <p className="im-fine" key={note}>
            {note}
          </p>
        ))}
        {changed.map((fix) => (
          <p className="im-fine im-fixed" key={`${fix.code}:${fix.currency}`}>
            {t("import.ticker_changed", { code: fix.code, symbol: fix.symbol })}
            <button
              className="im-btn im-btn-text"
              // Naming the code again is taking the change back.
              onClick={() => answer({ ...fix, code: fix.symbol, symbol: fix.code })}
              type="button"
            >
              {t("import.ticker_undo")}
            </button>
          </p>
        ))}
        {segments.length > 1 && (
          <div aria-hidden="true" className="im-bar">
            {segments.map((seg) => (
              <button
                className={`im-bar-seg im-bar-${seg.tone}`}
                key={seg.id}
                onClick={() => go(seg.id)}
                style={{ flexGrow: seg.n }}
                tabIndex={-1}
                title={`${seg.label}: ${vocab.num(seg.n, 0)}`}
                type="button"
              />
            ))}
          </div>
        )}
        {tiers.length > 1 && (
          <nav aria-label={t("import.tiers_label")} className="im-jumps">
            {tiers.map((tier) => (
              <button
                className={`im-jump im-jump-${tier.tone}`}
                key={tier.id}
                onClick={() => go(tier.id)}
                type="button"
              >
                <span aria-hidden="true" className="im-dot" />
                {tier.label}
                <span className="im-mono">{vocab.num(tier.n, 0)}</span>
              </button>
            ))}
          </nav>
        )}
      </header>

      {children?.(keep, preview)}

      <div className="im-tiers">
        {rejected > 0 && (
          <Tier
            id="im-rejected"
            note={t("import.tier_rejected_note")}
            title={`${t("import.tier_rejected")} · ${vocab.num(rejected, 0)}`}
            tone="bad"
          >
            {/* No links: a rejected symbol is malformed by definition. */}
            <RowTable
              brief
              issues="errors"
              link={false}
              rows={preview.rejected}
              tone="bad"
            />
            <p className="im-tier-foot">{t("import.rejected_fix")}</p>
          </Tier>
        )}

        {warned.length > 0 && (
          <Tier
            id="im-warned"
            note={t("import.tier_warned_note")}
            title={`${t("import.tier_warned")} · ${vocab.num(warned.length, 0)}`}
            tone="warn"
          >
            <RowTable brief issues="warnings" rows={warned} tone="warn" />
            {doubted.length > 0 && (
              <Doubted codes={doubted} onAnswer={answer} rows={preview.importable} />
            )}
            {/* The one warning with a consequence after the import: these
                rows hold at cost, unpriced, until the code is placed. */}
            {unlisted.length > 0 && (
              <Unlisted codes={unlisted} onPicked={onVenue} rows={preview.importable} />
            )}
          </Tier>
        )}

        {going.length > 0 ? (
          <>
            <Tier
              folded
              id="im-importable"
              note={
                rowsOpen
                  ? t("import.tier_importable_note")
                  : vocab.tn("import.fold_rows", going.length)
              }
              onToggle={setRowsOpen}
              open={rowsOpen}
              title={`${t("import.tier_importable")} · ${vocab.num(going.length, 0)}`}
              tone="ok"
            >
              <RowTable rows={going} tall />
            </Tier>
            {/* The model named these companies, and only the reader can tell
                a wrong name whose price happened to fit: never behind a fold. */}
            {preview.platform === "llm" && (
              <Wrong asked={[...doubted, ...unlisted]} onAnswer={answer} rows={going} />
            )}
          </>
        ) : (
          <p className="im-line-warn">
            {t(dupes.length > 0 ? "import.all_duplicates" : "import.no_importable")}
          </p>
        )}

        {dupes.length > 0 && (
          <Tier
            id="im-duplicates"
            note={t(
              keep ? "import.tier_duplicates_kept" : "import.tier_duplicates_note",
            )}
            title={`${t("import.tier_duplicates")} · ${vocab.num(dupes.length, 0)}`}
            tone="skip"
          >
            <RowTable brief issues="warnings" rows={dupes} />
            <label className="im-check">
              <input
                checked={keep}
                onChange={(event) => setKeep(event.target.checked)}
                type="checkbox"
              />
              {t("import.duplicates_keep")}
            </label>
          </Tier>
        )}

        {skipped > 0 && (
          <details
            className="im-skipped"
            id="im-skipped"
            onToggle={(event) => setSkippedOpen(event.currentTarget.open)}
            open={skippedOpen}
          >
            <summary>
              <Glyph name={GLYPH.skip} />
              <span className="im-h3">
                {t("import.tier_skipped")} · {vocab.num(skipped, 0)}
              </span>
              {manual > 0 ? (
                <span className="im-fine im-tone-warn">
                  {vocab.tn("import.skipped_manual", manual)}
                </span>
              ) : (
                <span className="im-fine">{t("import.tier_skipped_note")}</span>
              )}
            </summary>
            <div className="im-skipped-body">
              <SkippedGroups rows={preview.skipped} />
            </div>
          </details>
        )}
      </div>
    </section>
  );
}

function Tier({
  id,
  tone,
  title,
  note,
  folded,
  open,
  onToggle,
  children,
}: {
  id: string;
  tone: Tone;
  title: string;
  note: string;
  /** A list that asks for nothing: closed until the reader opens it. */
  folded?: boolean;
  open?: boolean;
  onToggle?: (open: boolean) => void;
  children: ReactNode;
}) {
  const head = (
    <>
      <Glyph name={GLYPH[tone]} />
      <h3 className="im-h3" id={`${id}-title`}>
        {title}
      </h3>
      <span className="im-fine">{note}</span>
      {folded && <Glyph name="down" />}
    </>
  );
  if (folded)
    return (
      <details
        aria-labelledby={`${id}-title`}
        className={`im-tier im-tier-${tone} im-tier-fold`}
        id={id}
        onToggle={(event) => onToggle?.(event.currentTarget.open)}
        open={open}
      >
        <summary className="im-tier-head">{head}</summary>
        {children}
      </details>
    );
  return (
    <section
      aria-labelledby={`${id}-title`}
      className={`im-tier im-tier-${tone}`}
      id={id}
    >
      <header className="im-tier-head">{head}</header>
      {children}
    </section>
  );
}
