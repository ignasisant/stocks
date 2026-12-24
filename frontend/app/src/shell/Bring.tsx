/** The way to the import, for an account that has not brought a book in yet. */

import type { Offer } from "../api.gen";
import { get } from "./api";
import { Icon } from "./Icon";
import { useT } from "./i18n";
import { Link } from "./router";
import { useApi } from "./useApi";

/** One line above a page that works without a book. */
export function BringBar() {
  const t = useT();
  return (
    <Link className="ag-bring" page="import">
      <Icon name="upload_file" size={18} />
      <span>{t("nav.bring")}</span>
      <Icon name="arrow_forward" size={18} />
    </Link>
  );
}

/**
 * Where a portfolio somebody shared is read, when there is one. An invitation
 * by email lands its reader on the first screen, which has no menu to find it
 * in; nothing shows for everybody else, nor while the answer is on its way.
 */
export function SharedBar() {
  const t = useT();
  const offers = useApi(() => get<Offer[]>("/sharing/with-me"), []);
  if (offers.state !== "loaded" || offers.data.length === 0) return null;
  return (
    <Link className="ag-bring" page="shared">
      <Icon name="group" size={18} />
      <span>{t("nav.shared")}</span>
      <Icon name="arrow_forward" size={18} />
    </Link>
  );
}

/** In place of a page that is about the reader's own positions. */
export function Locked() {
  const t = useT();
  return (
    <section aria-labelledby="ag-locked" className="ag-locked">
      <h1 id="ag-locked">{t("nav.locked_title")}</h1>
      <p>{t("nav.locked_body")}</p>
      <Link className="ag-btn ag-btn-cta" page="import">
        {t("nav.locked_cta")}
      </Link>
    </section>
  );
}
