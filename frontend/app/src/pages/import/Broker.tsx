/**
 * Whose statement this is, asked only when the file does not say.
 *
 * Every broker parser stamps its own name as the note's first word, and the
 * Fees and Custody views read the book by that word. A generic CSV stamps
 * nothing, so a lot written unattributed lands under whatever its notes
 * happened to start with, which is tedious to fix afterwards.
 */

import { useEffect, useMemo, useState } from "react";
import { useT } from "../../shell/i18n";
import { note } from "./api";
import type { Platform, Preview } from "./api";

/** `platforms.OTHER` — a real origin, just not one the registry parses. */
const OTHER = "other";

/**
 * Brands the ledger already knows by name, read off the platform registry.
 *
 * A platform that declares a domain is a broker; the generic CSV format
 * declares none. Two entries can share one brand (Revolut stocks and Revolut
 * crypto), and the origin is one word, so the domain deduplicates them. The
 * option's value is the platform key, which is the exact word the ledger
 * stores and the Fees view groups by — a typed-in label would normalise to a
 * different word for the same broker.
 */
function brands(platforms: Platform[]): Platform[] {
  const seen = new Set<string>();
  return platforms.filter((platform) => {
    if (!platform.domain || seen.has(platform.domain)) return false;
    seen.add(platform.domain);
    return true;
  });
}

export function BrokerField({
  platforms,
  preview,
  onChange,
  disabled = false,
  asked = false,
}: {
  platforms: Platform[];
  preview: Preview;
  /** The screen's own title already asks: the label is for a screen reader. */
  asked?: boolean;
  /** The origin as the ledger stores it; "" until one is named. */
  onChange: (origin: string) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const options = useMemo(() => brands(platforms), [platforms]);
  // The brokers with no importer yet (XTB, MyInvestor…) and any typed under
  // "other" on an earlier import (Finizens, say): offered by name, so one
  // broker is not spelled two ways.
  const known = preview.brokers ?? [];
  const [pick, setPick] = useState("");
  const [typed, setTyped] = useState("");

  // Said once per reading: the question a model-read file adds is the most
  // likely place to give up, and "asked" without a commit is how that shows.
  useEffect(() => note("broker_asked", "", preview.digest), [preview.digest]);

  // Naming the real broker beats "other", so a typed name wins over the
  // catch-all when both are present.
  const say = (picked: string, name: string) =>
    onChange(picked === OTHER ? name.trim() || OTHER : picked);

  return (
    <div className="im-broker">
      <label className={asked ? "ag-sr" : "im-label"} htmlFor="im-broker">
        {t("import.broker")}
      </label>
      <div className="im-broker-row">
        <select
          className="im-input"
          disabled={disabled}
          id="im-broker"
          onChange={(event) => {
            const picked = event.target.value;
            setPick(picked);
            say(picked, typed);
            // The key only: a typed name stays between the reader and the book.
            if (picked)
              note(
                "broker_answered",
                picked === OTHER ? "other" : picked,
                preview.digest,
              );
          }}
          value={pick}
        >
          <option value="">{t("import.broker_pick")}</option>
          {options.map((option) => (
            <option key={option.key} value={option.key}>
              {option.label}
            </option>
          ))}
          {known.map((broker) => (
            <option key={broker.key} value={broker.key}>
              {broker.label}
            </option>
          ))}
          <option value={OTHER}>{t("import.broker_other")}</option>
        </select>
        {pick === OTHER && (
          <input
            aria-label={t("import.broker_name")}
            autoComplete="off"
            className="im-input"
            disabled={disabled}
            enterKeyHint="done"
            onChange={(event) => {
              setTyped(event.target.value);
              say(pick, event.target.value);
            }}
            placeholder={t("import.broker_name")}
            type="text"
            value={typed}
          />
        )}
      </div>
      <p className="im-fine">{t("import.broker_help")}</p>
    </div>
  );
}
