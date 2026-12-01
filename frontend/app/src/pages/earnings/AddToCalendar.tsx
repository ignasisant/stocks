/**
 * "Add to your calendar": the page's dates as a feed Google and Apple Calendar
 * subscribe to and keep current.
 *
 * The link is a secret: it is the only thing a calendar app presents, so
 * whoever holds it reads the dates. It is asked for when the panel first
 * opens — the first ask makes it — and "Change link" replaces it, which ends
 * the old one at once. It carries names and days only, never an amount.
 */

import { useState } from "react";
import { send } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { absolute } from "../../share/link";

type Link = { path: string };

/** The feed's address on this origin; the API sits under `/api/v1`. */
export function feedUrl(path: string): string {
  return absolute(`/api/v1${path}`);
}

export function webcal(url: string): string {
  return url.replace(/^https?:/, "webcal:");
}

export function googleAdd(url: string): string {
  return `https://calendar.google.com/calendar/r?cid=${encodeURIComponent(webcal(url))}`;
}

export default function AddToCalendar() {
  const t = useT();
  const [open, setOpen] = useState(false);
  const [url, setUrl] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [copied, setCopied] = useState(false);

  const ask = (path: string) => {
    setBusy(true);
    setFailed(false);
    send<Link>("POST", path, undefined, { touches: [] })
      .then((body) => {
        setUrl(feedUrl(body.path));
        setCopied(false);
      })
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  };

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && !url && !busy) ask("/earnings/feed");
  };

  const copy = () => {
    if (!url) return;
    navigator.clipboard
      .writeText(url)
      .then(() => setCopied(true))
      .catch(() => setFailed(true));
  };

  return (
    <div className="earn-feed">
      <button
        type="button"
        className="ag-btn earn-feed-btn"
        aria-expanded={open}
        aria-controls="earn-feed-panel"
        onClick={toggle}
      >
        {t("earnings.add_cal")}
      </button>
      {open && (
        <div
          id="earn-feed-panel"
          className="earn-feed-panel"
          role="group"
          aria-label={t("earnings.add_cal_title")}
        >
          <p className="earn-feed-help">{t("earnings.add_cal_help")}</p>
          {url && (
            <>
              <label className="earn-feed-field">
                <span>{t("earnings.add_cal_url")}</span>
                <input
                  type="text"
                  readOnly
                  value={url}
                  onFocus={(event) => event.currentTarget.select()}
                />
              </label>
              <div className="earn-feed-actions">
                <button type="button" className="ag-btn" onClick={copy}>
                  {copied ? t("earnings.add_cal_copied") : t("earnings.add_cal_copy")}
                </button>
                <a className="ag-btn" href={webcal(url)}>
                  {t("earnings.add_cal_apple")}
                </a>
                <a
                  className="ag-btn"
                  href={googleAdd(url)}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  {t("earnings.add_cal_google")}
                </a>
              </div>
              <div className="earn-feed-rotate">
                <button
                  type="button"
                  className="earn-feed-link"
                  disabled={busy}
                  onClick={() => ask("/earnings/feed/rotate")}
                >
                  {t("earnings.add_cal_rotate")}
                </button>
                <span>{t("earnings.add_cal_rotate_help")}</span>
              </div>
            </>
          )}
          {failed && (
            <p className="earn-feed-help" role="alert">
              {t("earnings.add_cal_error")}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
