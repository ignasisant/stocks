import type { Snapshot } from "./api.ts";
import { ago, full } from "./format.ts";
import { FIRST_DAYS, news, newsSince } from "./news.ts";

const TONES = { up: "bo-up-text", warn: "bo-warn-text", down: "bo-down-text" };

/** What is new since the owner last said "seen": the first thing on the page. */
export function NewsCard({
  data,
  now,
  onOpen,
  onSeen,
}: {
  data: Snapshot;
  now: number;
  onOpen: (id: string) => void;
  onSeen: () => void;
}) {
  const list = news(data.users, newsSince(data, now));
  return (
    <section className="bo-card bo-news" aria-labelledby="bo-news-title">
      <div className="bo-bars-head">
        <div>
          <h2 id="bo-news-title">Novedades</h2>
          <p className="bo-faint" title={full(data.seen)}>
            {data.seen
              ? `Desde que lo marcaste como visto, ${ago(data.seen, now)}`
              : `Últimos ${FIRST_DAYS} días`}
          </p>
        </div>
        {list.length > 0 && (
          <button type="button" className="bo-button bo-button-quiet" onClick={onSeen}>
            Marcar como visto
          </button>
        )}
      </div>
      {list.length ? (
        <ul>
          {list.map((n) => (
            <li key={n.user.id}>
              <button
                type="button"
                className="bo-link"
                title={n.user.label}
                onClick={() => onOpen(n.user.id)}
              >
                {n.user.label}
              </button>
              <span className="bo-news-items">
                {n.items.map((i) => (
                  <span
                    key={`${i.at}-${i.text}`}
                    className={i.tone && TONES[i.tone]}
                    title={full(i.at)}
                  >
                    {i.text}
                  </span>
                ))}
              </span>
              <span className="bo-faint">{ago(n.at, now)}</span>
            </li>
          ))}
        </ul>
      ) : (
        <p>Nada nuevo.</p>
      )}
    </section>
  );
}
