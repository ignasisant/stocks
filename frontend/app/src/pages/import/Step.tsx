/**
 * One screen of the import: one question, its answers, and the way out.
 *
 * Every step is this frame, so the reader learns it once: "Back" top left,
 * "Discard" top right, the question as the page's heading, then the answers as
 * rows as tall as a thumb. A step that arrives takes the top of the screen and
 * the focus with it. A step drawn where the last one was scrolled to is a step
 * nobody sees, which is how a chosen file came to look like nothing happened.
 */

import { useEffect, useRef } from "react";
import type { ReactNode } from "react";
import { useT } from "../../shell/i18n";
import { Glyph } from "./Glyph";

export function Step({
  title,
  lede,
  label,
  lead,
  onBack,
  onDiscard,
  quiet = false,
  children,
}: {
  title: string;
  lede?: ReactNode;
  /** Where the reader is: "Question 1 of 2". */
  label?: string;
  /** A mark beside the title: the company the step is about. */
  lead?: ReactNode;
  onBack?: () => void;
  onDiscard?: () => void;
  /** The first screen of a page load: the focus is the reader's still. */
  quiet?: boolean;
  children?: ReactNode;
}) {
  const t = useT();
  const heading = useRef<HTMLHeadingElement>(null);
  const still = useRef(quiet);
  useEffect(() => {
    if (still.current) return;
    window.scrollTo(0, 0);
    heading.current?.focus({ preventScroll: true });
  }, []);
  return (
    <section aria-labelledby="ims-title" className="ims">
      {(onBack || onDiscard || label) && (
        <div className="ims-bar">
          {onBack && (
            <button className="ims-back" onClick={onBack} type="button">
              <span aria-hidden="true">‹ </span>
              {t("nav.back")}
            </button>
          )}
          <span className="ims-label">{label}</span>
          {onDiscard && (
            <button className="ims-link" onClick={onDiscard} type="button">
              {t("import.rv_discard")}
            </button>
          )}
        </div>
      )}
      <header className="ims-head">
        <div className="ims-title-row">
          {lead}
          <h1 className="ims-h1" id="ims-title" ref={heading} tabIndex={-1}>
            {title}
          </h1>
        </div>
        {lede && <p className="ims-lede">{lede}</p>}
      </header>
      {children}
    </section>
  );
}

/** The answers of a step, or the companies of a lot: one press each. */
export function Choices({ label, children }: { label?: string; children: ReactNode }) {
  return (
    <div
      aria-label={label}
      className="ims-rows"
      role={label === undefined ? undefined : "group"}
    >
      {children}
    </div>
  );
}

export function Choice({
  title,
  sub,
  lead,
  onClick,
}: {
  title: ReactNode;
  sub?: ReactNode;
  lead?: ReactNode;
  onClick: () => void;
}) {
  return (
    <button className="ims-row" onClick={onClick} type="button">
      {lead}
      <span className="ims-row-text">
        <span className="ims-row-title">{title}</span>
        {sub && <span className="ims-row-sub">{sub}</span>}
      </span>
      <Glyph name="right" />
    </button>
  );
}
