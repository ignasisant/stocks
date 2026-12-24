/** The fields a row is typed in, shared by the correction of one and the
 *  positions written by hand. */

import { useId } from "react";
import type { ReactNode } from "react";
import { useT } from "../../shell/i18n";
import { MIN_DAY, today } from "./dating";

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="ims-field">
      <span className="ims-field-label">{label}</span>
      {children}
    </label>
  );
}

/** A day. An empty date field paints nothing at all on an iPhone, so what goes
 *  in it is said over it. */
export function Day({
  value,
  onChange,
  disabled,
}: {
  value: string;
  onChange: (day: string) => void;
  disabled?: boolean;
}) {
  const t = useT();
  return (
    <Field label={t("import.rv_date")}>
      <span className="ims-date">
        <input
          className="ims-input"
          disabled={disabled}
          max={today()}
          min={MIN_DAY}
          onChange={(event) => onChange(event.target.value)}
          required
          type="date"
          value={value}
        />
        <span aria-hidden="true" className="ims-date-hint">
          {t("import.rv_date_pick")}
        </span>
      </span>
    </Field>
  );
}

export function Amount({
  label,
  value,
  onChange,
  disabled,
}: {
  label: string;
  value: string;
  onChange: (text: string) => void;
  disabled?: boolean;
}) {
  return (
    <Field label={label}>
      <input
        autoComplete="off"
        className="ims-input"
        disabled={disabled}
        inputMode="decimal"
        onChange={(event) => onChange(event.target.value)}
        type="text"
        value={value}
      />
    </Field>
  );
}

/** An amount and the currency it is in, one control. */
export function Priced({
  label,
  value,
  onChange,
  currency,
  currencies,
  onCurrency,
  disabled,
}: {
  label: string;
  value: string;
  onChange: (text: string) => void;
  currency: string;
  currencies: readonly string[];
  onCurrency: (code: string) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const id = useId();
  return (
    <div className="ims-field">
      <label className="ims-field-label" htmlFor={id}>
        {label}
      </label>
      <span className="ims-priced">
        <input
          autoComplete="off"
          className="ims-input"
          disabled={disabled}
          id={id}
          inputMode="decimal"
          onChange={(event) => onChange(event.target.value)}
          type="text"
          value={value}
        />
        <select
          aria-label={t("import.rv_currency")}
          className="ims-input"
          disabled={disabled}
          onChange={(event) => onCurrency(event.target.value)}
          value={currency}
        >
          {currencies.map((code) => (
            <option key={code} value={code}>
              {code}
            </option>
          ))}
        </select>
      </span>
    </div>
  );
}
