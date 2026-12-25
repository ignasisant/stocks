import { useState } from "react";
import { Loaded, Refreshable, Skeleton } from "../../shell/Layout";
import { useT } from "../../shell/i18n";
import { Link } from "../../shell/router";
import type { Query } from "../../shell/useApi";
import { lastImport, undoLast } from "./api";
import type { Book, Result } from "./api";
import { jump } from "./Card";
import { Glyph } from "./Glyph";
import { Money } from "./Money";
import { Rich } from "./Rich";
import { Step } from "./Step";
import { RowTable } from "./Tables";
import type { Kinds, Money as Figures } from "./tally";
import { useVocabulary } from "./text";

/**
 * What the commit did — which is not what the preview predicted it would do.
 *
 * The commit validates the previewed rows again against a ledger that may have
 * moved, so it can refuse rows the preview accepted. Those are reported here rather
 * than dropped quietly, and their count is said even when it is zero.
 */
export type Booked = {
  kinds: Kinds;
  fresh: number | null;
  /** In the reader's currency (`base`); null where no rate came. */
  money: Figures | null;
  base: string | null;
};

/** A first import has nothing to add to: one number says it. */
function doneKey(imported: number, total: number): string {
  if (total > imported) return "import.done_sentence";
  return imported === 1 ? "import.done_first_one" : "import.done_first";
}

export function Committed({
  booked,
  gaps,
  ledger,
  result,
  onAgain,
  onOpen,
  onUndone,
}: {
  booked: Booked | null;
  /** The batch was taken back: nothing of it is left to show. */
  onUndone: () => void;
  /** Splits the scan after this commit found missing from the book. */
  gaps: number;
  ledger: Query<Book>;
  result: Result;
  /** Absent on the first import, whose one way on is `onOpen`. */
  onAgain?: () => void;
  /** Open the app the lot has just unlocked; absent where it is open. */
  onOpen?: () => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  // Undo asks first: the rail's button acts at once, this one sits under a
  // "done" the reader may have taken for final, so it says what it removes.
  const [asking, setAsking] = useState(false);
  const [undoing, setUndoing] = useState(false);
  const undo = async () => {
    setUndoing(true);
    try {
      // The undo takes back the last import, whichever it is: say so only of
      // this one. Another tab may have imported since, and that batch is not
      // what this card promised to remove.
      const latest = await lastImport();
      if (latest.imported_at === result.imported_at) await undoLast();
    } catch {
      // Nothing was removed; the record re-read below says what is left.
    } finally {
      setUndoing(false);
      setAsking(false);
      onUndone();
    }
  };
  const kpis: [string, number | null][] = booked
    ? [
        ["import.done_k_buys", booked.kinds.buys],
        ["import.done_k_sells", booked.kinds.sells],
        ["import.done_k_dividends", booked.kinds.dividends],
        ["import.done_k_new", booked.fresh],
      ]
    : [];
  if (asking)
    return (
      <Step key="undo" lede={t("import.rv_undo_sure")} title={t("import.undo_ask")}>
        <div className="ims-foot-still">
          <button
            className="ims-go"
            disabled={undoing}
            onClick={() => setAsking(false)}
            type="button"
          >
            {t("import.undo_no")}
          </button>
          <button
            className="ims-second"
            disabled={undoing}
            onClick={() => void undo()}
            type="button"
          >
            {t("import.undo_yes")}
          </button>
        </div>
      </Step>
    );

  const saved = result.imported > 0;
  return (
    <Step
      key="done"
      lead={
        saved ? (
          <span aria-hidden="true" className="ims-done-mark">
            <Glyph name="check" />
          </span>
        ) : null
      }
      title={t(
        !saved
          ? "import.rv_done_none"
          : onOpen
            ? "import.rv_done_title"
            : "import.rv_done_more",
      )}
    >
      <div className="ims-part im-done">
        <Loaded query={ledger} skeleton={<Skeleton rows={1} />}>
          {(count) => (
            <Refreshable>
              <p>
                <Rich
                  text={t(doneKey(result.imported, count.total), {
                    n: vocab.num(result.imported, 0),
                    // Until the book is read again this is its count from before.
                    total: vocab.num(Math.max(count.total, result.imported), 0),
                  })}
                />
              </p>
            </Refreshable>
          )}
        </Loaded>
        {result.broker === "demo" && (
          <p className="im-fine">{t("portfolio.demo_banner")}</p>
        )}
        {(result.replaced ?? 0) > 0 && (
          <p className="im-fine">
            {vocab.tn("import.rv_done_replaced", result.replaced ?? 0)}
          </p>
        )}
        {result.rejected.length > 0 && (
          <p className="im-fine">
            {vocab.tn("import.rv_done_refused", result.rejected.length)}
          </p>
        )}
        {(result.duplicates ?? 0) > 0 && (
          <p className="im-fine">
            {vocab.tn("import.done_duplicates", result.duplicates ?? 0)}
          </p>
        )}
      </div>
      {booked?.money && booked.base && (
        <Money base={booked.base} figures={booked.money} />
      )}
      {kpis.some(([, n]) => n) && (
        <dl className="im-done-kpis">
          {kpis
            .filter(([, n]) => n !== null && n > 0)
            .map(([key, n]) => (
              <div className="im-done-kpi" key={key}>
                <dt>{t(key)}</dt>
                <dd>{vocab.num(n ?? 0, 0)}</dd>
              </div>
            ))}
        </dl>
      )}
      {/* Said in the commit's own card: shares bought before a split read as
          a vast loss, and that must not be the first thing the book shows. */}
      {gaps > 0 && (
        <button
          className="im-done-fix"
          onClick={() => jump("im-repairs")}
          type="button"
        >
          <Glyph name="info" />
          <span>{vocab.tn("import.splits_banner", gaps)}</span>
          <Glyph name="right" />
        </button>
      )}
      {result.rejected.length > 0 && (
        <RowTable
          brief
          issues="errors"
          link={false}
          rows={result.rejected}
          tone="bad"
        />
      )}
      <div className="ims-foot-still">
        {onOpen ? (
          <button className="ims-go" onClick={onOpen} type="button">
            {t("import.rv_open")}
          </button>
        ) : (
          <>
            <Link className="ims-go" page="portfolio">
              {t("import.rv_open")}
            </Link>
            {onAgain && (
              <button className="ims-second" onClick={onAgain} type="button">
                {t("import.import_another")}
              </button>
            )}
          </>
        )}
        {saved && (
          <button className="ims-quiet" onClick={() => setAsking(true)} type="button">
            {t("import.rv_undo")}
          </button>
        )}
      </div>
    </Step>
  );
}
