/**
 * What was published about the company lately: headlines that name it and its
 * 8-Ks, each a link to the original. Nothing is summarised or rated; the
 * reader opens the source.
 */

import { useLang, useT } from "../../shell/i18n";
import { calendarDay } from "../../shell/dates";
import { Card, Tag } from "./ui";
import type { FeedFiling, NewsFeed } from "./types";

/** An 8-K's item codes as words, the known ones only (9.01 is just exhibits). */
export function itemKeys(items: string[]): string[] {
  return items.filter((code) => code !== "9.01").map((code) => code.replace(".", "_"));
}

export function NewsFeedSection({ data }: { data: NewsFeed }) {
  const t = useT();
  const lang = useLang();
  if (!data.headlines.length && !data.filings.length) return null;
  const topics = (f: FeedFiling) =>
    itemKeys(f.items)
      .map((key) =>
        t.has(`ticker.feed_item_${key}`) ? t(`ticker.feed_item_${key}`) : null,
      )
      .filter((word): word is string => word !== null)
      .join(" · ");
  return (
    <Card fold="feed" title={t("ticker.feed_title")} note={t("ticker.feed_caption")}>
      <div className="tk-feed">
        {data.headlines.length ? (
          <div>
            <h3 className="tk-subhead">{t("ticker.feed_headlines")}</h3>
            <ul className="tk-feed-list">
              {data.headlines.map((h) => (
                <li key={h.url}>
                  <a href={h.url} target="_blank" rel="noopener noreferrer">
                    {h.title}
                  </a>
                  <span className="tk-feed-meta">
                    {h.publisher} · {calendarDay(h.published, lang, false)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {data.filings.length ? (
          <div>
            <h3 className="tk-subhead">{t("ticker.feed_filings")}</h3>
            <ul className="tk-feed-list">
              {data.filings.map((f) => (
                <li key={f.url}>
                  <a href={f.url} target="_blank" rel="noopener noreferrer">
                    <Tag>{f.form}</Tag> {topics(f) || t("ticker.feed_item_other")}
                  </a>
                  <span className="tk-feed-meta">
                    {calendarDay(f.filed, lang, false)}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
      </div>
    </Card>
  );
}
