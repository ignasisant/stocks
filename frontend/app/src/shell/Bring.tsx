/** The way to the import, for an account that has not brought a book in yet. */

import { Icon } from "./Icon";
import { useT } from "./i18n";
import { Link } from "./router";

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
