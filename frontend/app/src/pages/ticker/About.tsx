/**
 * What the company is, in a few facts a reader would otherwise open another
 * site for: what it does, where, how many people, who runs it.
 */

import { useState } from "react";
import { useLang, useT } from "../../shell/i18n";
import { DASH, decimal, isNum, compactMoneyIn } from "../../shell/format";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card } from "./ui";
import type { About } from "./types";

/** The site as a link label: no scheme, no www, no trailing slash. */
export function siteLabel(url: string): string {
  return url
    .replace(/^https?:\/\//, "")
    .replace(/^www\./, "")
    .replace(/\/$/, "");
}

export function AboutSection({ data }: { data: About }) {
  const t = useT();
  const lang = useLang();
  const [open, setOpen] = useState(false);
  if (!data.summary && !data.sector) return null;
  const where = [data.city, data.country].filter(Boolean).join(", ");
  const perHead =
    isNum(data.revenue_per_employee) && data.currency
      ? (compactMoneyIn(lang, data.currency)(data.revenue_per_employee) ?? DASH)
      : DASH;
  return (
    <Card fold="about" title={t("ticker.about_title")} note={t("ticker.about_caption")}>
      {data.summary ? (
        <div className="tk-about-copy">
          <p className="tk-about-summary" data-open={open || undefined}>
            {data.summary}
          </p>
          <button
            type="button"
            className="tk-about-toggle"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {t(open ? "ticker.about_less" : "ticker.about_more")}
          </button>
        </div>
      ) : null}
      <KpiGrid>
        <Kpi
          label={t("ticker.about_sector")}
          value={data.sector ?? DASH}
          note={data.industry ?? DASH}
        />
        <Kpi label={t("ticker.about_where")} value={where || DASH} />
        <Kpi
          label={t("ticker.about_employees")}
          value={
            (isNum(data.employees) ? decimal(data.employees, { digits: 0 }) : null) ??
            DASH
          }
          note={t("ticker.about_per_head", { amount: perHead })}
          help={t("ticker.about_per_head_help")}
        />
        <Kpi
          label={t("ticker.about_ceo")}
          value={data.ceo ?? DASH}
          note={data.ceo_title ?? DASH}
        />
      </KpiGrid>
      {data.website ? (
        <p className="tk-about-site">
          <a href={data.website} target="_blank" rel="noopener noreferrer">
            {siteLabel(data.website)}
          </a>
        </p>
      ) : null}
    </Card>
  );
}
