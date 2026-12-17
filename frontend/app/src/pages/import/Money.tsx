/**
 * What a batch is worth in money: put in, worth today, dividends. Shared by
 * the review (rows about to be written) and the receipt (rows that were).
 *
 * The figures come from `moneyOf`, so cost and value are over the same priced
 * buys, and the gain carries no percentage when there is nothing sensible to
 * measure it on.
 */

import { useT } from "../../shell/i18n";
import type { Money as Figures } from "./tally";
import { useVocabulary } from "./text";

export function Money({ figures, base }: { figures: Figures; base: string }) {
  const t = useT();
  const vocab = useVocabulary();
  const sign = (value: number) =>
    `${value > 0 ? "+" : ""}${vocab.money(value, base)}`;
  const tone =
    figures.gain === null || figures.gain === 0
      ? undefined
      : figures.gain > 0
        ? "im-money-up"
        : "im-money-down";
  return (
    <>
      <dl className="im-money">
        <div>
          <dt>{t("import.money_put")}</dt>
          <dd>{vocab.money(figures.put, base)}</dd>
        </div>
        <div>
          <dt>{t("import.money_worth")}</dt>
          <dd>
            {figures.value === null ? "—" : vocab.money(figures.value, base)}
            {figures.gain !== null && (
              <small className={tone}>
                {sign(figures.gain)}
                {figures.pct !== null && ` · ${vocab.pct(figures.pct)}`}
              </small>
            )}
          </dd>
        </div>
        <div>
          <dt>{t("import.money_div")}</dt>
          <dd>{vocab.money(figures.dividends, base)}</dd>
        </div>
      </dl>
      {figures.unpriced > 0 && (
        <p className="im-fine">{vocab.tn("import.money_note", figures.unpriced)}</p>
      )}
    </>
  );
}
