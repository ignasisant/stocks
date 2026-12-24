/**
 * Naming the origin, and writing the rows.
 *
 * Attribution first: every broker parser stamps its own name as the note's
 * first word, and the Fees and Custody views read the book by that word. A
 * generic ledger CSV can come from anywhere and stamps nothing, so `broker` is
 * asked for before the commit button becomes pressable — a batch committed
 * unattributed lands under whatever its notes happened to start with and is
 * tedious to fix afterwards.
 *
 * Then the commit, which sends the rows the preview showed and has them
 * re-validated rather than trusting its verdict: the ledger is shared mutable
 * state, and a row that was importable ten seconds ago can be a duplicate now.
 * The rows, not the file, because the model that read the file may not read it
 * the same way twice — what is written is exactly what was reviewed.
 *
 * It is drawn as a bar pinned over the tiers — to the top of the screen beside
 * a wide table, to the bottom on a phone — so the one press the page exists for
 * never scrolls away. The broker question sits just above it, unpinned. A button that cannot be pressed yet says why underneath;
 * a disabled control with no reason reads as a broken one.
 */

import { useState } from "react";
import { useT } from "../../shell/i18n";
import { useAccount } from "../../shell/session";
import { Status } from "../../ui/Status";
import { MAX_BYTES, commit, written } from "./api";
import type { Platform, Preview, Refusal, Result, Row, Staged } from "./api";
import { BrokerField } from "./Broker";
import { Eyebrow } from "./Card";
import { names } from "./repairs";
import { Rich } from "./Rich";
import { newPositions } from "./tally";
import { useVocabulary } from "./text";
import type { WipeChoice } from "./Wipe";

/** The one write of the import, and what the server said if it refused. */
export function useWrite(
  staged: Staged,
  wipe: WipeChoice,
  onCommitted: (result: Result, sent: Row[]) => void,
) {
  const [busy, setBusy] = useState(false);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const write = async (preview: Preview, origin: string, keep: boolean) => {
    setBusy(true);
    setRefusal(null);
    try {
      const outcome = await commit(preview, staged, origin, wipe, keep);
      if (outcome.ok) onCommitted(outcome.value, written(preview, keep));
      else setRefusal(outcome.refusal);
    } catch {
      // Not a refusal the API spelled out — the ledger is untouched either way.
      setRefusal({ kind: "refused", detail: "" });
    } finally {
      setBusy(false);
    }
  };
  return { busy, refusal, write };
}

export function Refused({ refusal, staged }: { refusal: Refusal; staged: Staged }) {
  const t = useT();
  return (
    <div className="im-line-bad" role="alert">
      <p>
        {refusal.kind === "changed"
          ? t("import.file_changed")
          : refusal.kind === "too_large"
            ? t("import.file_too_large", {
                size: (staged.bytes / (1024 * 1024)).toFixed(1),
                cap: MAX_BYTES / (1024 * 1024),
              })
            : t("import.commit_failed")}
      </p>
      <p>{t("import.nothing_written")}</p>
    </div>
  );
}

export function CommitPanel({
  platforms,
  staged,
  preview,
  wipe,
  keep,
  before,
  held,
  onCommitted,
}: {
  platforms: Platform[];
  staged: Staged;
  preview: Preview;
  /** Replace the book rather than add to it, and the address that confirms it. */
  wipe: WipeChoice;
  /** Write the rows the book already holds too. */
  keep: boolean;
  /** Rows the book holds now (the sample's aside), null until it is read. */
  before?: number | null;
  /** Tickers held now, null until read: what separates a new position. */
  held?: ReadonlySet<string> | null;
  /** The commit's answer, and the rows that were sent to it. */
  onCommitted: (result: Result, sent: Row[]) => void;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const me = useAccount();
  const [origin, setOrigin] = useState("");
  const { busy, refusal, write } = useWrite(staged, wipe, onCommitted);

  const rows = written(preview, keep).length;
  const dupes = keep ? 0 : preview.importable.length - rows;
  const rejected = preview.rejected.length;
  const skipped = preview.skipped.length;

  // The first thing still missing, in the order a reader would fix them. A
  // wipe that is asked for and not confirmed is refused by the route with a
  // 422; pressing the button to learn that would be a press that might have
  // emptied the book.
  const missing =
    rows === 0
      ? t(dupes > 0 ? "import.all_duplicates" : "import.no_importable")
      : preview.needs_broker && origin === ""
        ? t("import.broker_missing")
        : wipe.on && !names(wipe.confirm, me.email ?? "")
          ? t("import.commit_needs_email")
          : null;

  // What the commit leaves behind, said beside what it writes: the tiers below
  // are the detail, this is the sentence a reader decides on.
  const left =
    rejected > 0 && skipped > 0
      ? t("import.confirm_left_both", {
          rejected: vocab.num(rejected, 0),
          skipped: vocab.num(skipped, 0),
        })
      : rejected > 0
        ? t("import.confirm_left_rejected", { n: vocab.num(rejected, 0) })
        : skipped > 0
          ? t("import.confirm_left_skipped", { n: vocab.num(skipped, 0) })
          : "";
  // What the book becomes: its count after, and the names it has not held.
  const fresh = held ? newPositions(written(preview, keep), held).length : 0;
  const change =
    before == null
      ? ""
      : [
          t("import.confirm_change", {
            before: vocab.num(before, 0),
            after: vocab.num(wipe.on ? rows : before + rows, 0),
          }),
          fresh > 0 ? vocab.tn("import.confirm_new", fresh) : "",
        ]
          .filter(Boolean)
          .join(" · ");
  const twice = dupes > 0 ? vocab.tn("import.confirm_left_duplicates", dupes) : "";

  return (
    <>
      {/* Above the pinned bar rather than inside it: the question, its field
          and its help are three lines, and a bar that tall pinned to a phone's
          foot would cover half the rows it is asking about. */}
      {preview.needs_broker && (
        <BrokerField
          disabled={busy}
          onChange={setOrigin}
          platforms={platforms}
          preview={preview}
        />
      )}
      <div aria-label={t("import.confirm")} className="im-confirm" role="region">
        <div className="im-confirm-main">
          <div className="im-confirm-text">
            <Eyebrow>{t("import.confirm")}</Eyebrow>
            {busy ? (
              <Status label={vocab.tn("import.work_committing", rows)} />
            ) : (
              <>
                <span className="im-confirm-long">
                  <Rich text={vocab.tn("import.confirm_rows", rows)} /> {left} {twice}
                  {change && <span className="im-confirm-change">{change}</span>}
                </span>
                <span className="im-confirm-short">
                  <strong>{vocab.tn("import.rows_count", rows)}</strong>
                  {rejected > 0 && (
                    <small>{vocab.tn("import.rejected_left", rejected)}</small>
                  )}
                  {change && <small>{change}</small>}
                </span>
              </>
            )}
          </div>
          <button
            className="im-btn im-btn-primary im-btn-go"
            disabled={missing !== null || busy}
            onClick={() =>
              void write(preview, preview.needs_broker ? origin : "", keep)
            }
            type="button"
          >
            <span className="im-confirm-long">{t("import.confirm_button")}</span>
            <span className="im-confirm-short">{t("import.confirm_short")}</span>
          </button>
        </div>

        {missing && !busy && <p className="im-line-warn">{missing}</p>}

        {refusal && <Refused refusal={refusal} staged={staged} />}
      </div>
    </>
  );
}
