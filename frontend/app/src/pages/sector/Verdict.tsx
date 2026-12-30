/**
 * The written read under the podium.
 *
 * Over `GET`/`POST /sectors/{sector}/verdict`. The GET never spends and answers
 * with the stored read or the computed stand-in; the POST has one written. For
 * a signed-in reader the page asks for it on arrival — a read that has to be
 * requested with a button is a read nobody requests — and the server keys the
 * stored one by tonight's scan, so arriving twice the same night spends once.
 *
 * Its own card, like the podium above it. Without one the read sits loose
 * between the podium and the table and parses as page copy, which is the wrong
 * claim for the one block on this page a model wrote.
 */

import { type ReactNode, useEffect, useState } from "react";
import { get, send } from "../../shell/api";
import { useLang, useT } from "../../shell/i18n";
import { Skeleton } from "../../shell/Layout";

type Read = {
  sector: string;
  as_of: string;
  lang: string;
  headline: string;
  bullets: string[];
  written: boolean;
};

export function Verdict({
  sector,
  written = true,
  children,
}: {
  sector: string;
  /** False when the podium on screen is not the one the read is about. */
  written?: boolean;
  /** The podium side by side (`TopThree`): drawn whether or not a read is. */
  children?: ReactNode;
}) {
  const t = useT();
  const lang = useLang();
  const [read, setRead] = useState<Read | null>(null);
  const [writing, setWriting] = useState(false);
  // The stored read is being asked for: not the same as there being none, and
  // its lines keep their room meanwhile, so the three under them are not
  // pushed down when it lands.
  const [asking, setAsking] = useState(written);

  useEffect(() => {
    if (!written) {
      setRead(null);
      setAsking(false);
      return;
    }
    let alive = true;
    const at = `/sectors/${encodeURIComponent(sector)}/verdict`;
    setRead(null);
    setAsking(true);
    (async () => {
      try {
        const stored = await get<Read>(at, { lang });
        if (!alive) return;
        setAsking(false);
        if (stored.written) {
          setRead(stored);
          return;
        }
        // The stored stand-in is on screen at once; the assistant's own read
        // replaces it when (and if) it lands, instead of a skeleton for the
        // whole wait.
        setRead(stored);
        setWriting(true);
        const fresh = await send<Read>(
          "POST",
          `${at}?lang=${encodeURIComponent(lang)}`,
          undefined,
          { touches: ["/sectors"] },
        ).catch(() => stored);
        if (alive) setRead(fresh);
      } catch {
        if (alive) setRead(null);
      } finally {
        if (alive) {
          setWriting(false);
          setAsking(false);
        }
      }
    })();
    return () => {
      alive = false;
    };
  }, [sector, lang, written]);

  if (!read && !writing && !asking && !children) return null;
  return (
    <section className="ag-sec-card ag-sec-verdict">
      <h2 className="ag-sec-h2">{t("sector.verdict_title")}</h2>
      {!read && asking && !writing ? (
        <Skeleton rows={3} />
      ) : !read && !writing ? null : !read ? (
        <>
          <Skeleton rows={3} />
          <p className="ag-sec-caption">{t("sector.verdict_waiting")}</p>
        </>
      ) : (
        <>
          <p className="ag-sec-verdict-head">{read.headline}</p>
          {read.bullets.map((line, i) => (
            <p key={i} className="ag-sec-verdict-line">
              {line}
            </p>
          ))}
          {/* Said plainly when nothing was written: a stand-in that looked like
              the assistant's read would be the wrong claim twice over. */}
          {writing && (
            <p className="ag-sec-verdict-note">{t("sector.verdict_waiting")}</p>
          )}
          {!read.written && !writing && (
            <p className="ag-sec-verdict-note">{t("sector.verdict_computed")}</p>
          )}
        </>
      )}
      {children}
    </section>
  );
}
