/**
 * What an assistant import did, kept under the thread: the money it moved and
 * a way back. The note the server files says the same in words and survives a
 * reload; this card is the one that can act, so it lives only as long as the
 * batch is still the last one.
 *
 * Undo takes back the account's last import, whichever it is, so it is asked
 * of this one only when `/import/last` still names it.
 */

import { useState } from "react";
import { lastImport, undoLast } from "../pages/import/api";
import { Money } from "../pages/import/Money";
import type { Money as Figures } from "../pages/import/tally";
import { useVocabulary } from "../pages/import/text";
import { useT } from "../shell/i18n";

export type Receipt = {
  imported: number;
  total: number;
  importedAt: string;
  base: string | null;
  money: Figures | null;
  buys: number;
  sells: number;
  dividends: number;
};

export function ImportReceipt({ receipt }: { receipt: Receipt }) {
  const t = useT();
  const vocab = useVocabulary();
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [undone, setUndone] = useState(false);
  const undo = async () => {
    setBusy(true);
    try {
      const latest = await lastImport();
      if (latest.imported_at === receipt.importedAt) await undoLast();
    } catch {
      // Nothing was removed; the card goes either way, the Import page says what is left.
    } finally {
      setBusy(false);
      setAsking(false);
      setUndone(true);
    }
  };
  if (undone)
    return (
      <section className="ag-chat-import" aria-live="polite">
        <p className="ag-chat-hint">{t("chat.import_receipt_undone")}</p>
      </section>
    );
  const kinds: [string, number][] = [
    ["import.done_k_buys", receipt.buys],
    ["import.done_k_sells", receipt.sells],
    ["import.done_k_dividends", receipt.dividends],
  ];
  return (
    <section className="ag-chat-import" aria-live="polite">
      <p>
        {t("chat.import_receipt", {
          n: vocab.num(receipt.imported, 0),
          total: vocab.num(receipt.total, 0),
        })}
      </p>
      {receipt.money && receipt.base && (
        <Money base={receipt.base} figures={receipt.money} />
      )}
      <p className="ag-chat-hint">
        {kinds
          .filter(([, n]) => n > 0)
          .map(([key, n]) => `${t(key)} ${vocab.num(n, 0)}`)
          .join(" · ")}
      </p>
      {asking ? (
        <div
          className="ag-chat-import-acts"
          role="group"
          aria-label={t("import.undo_ask")}
        >
          <button
            className="ag-btn"
            disabled={busy}
            onClick={() => void undo()}
            type="button"
          >
            {t("import.undo_yes")}
          </button>
          <button
            className="ag-btn"
            disabled={busy}
            onClick={() => setAsking(false)}
            type="button"
          >
            {t("import.undo_no")}
          </button>
        </div>
      ) : (
        <button className="ag-chat-link" onClick={() => setAsking(true)} type="button">
          {t("import.undo_ask")}
        </button>
      )}
    </section>
  );
}
