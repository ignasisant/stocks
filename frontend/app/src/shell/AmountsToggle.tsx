/**
 * The eye: hides the reader's amounts and share counts everywhere, and shows
 * them again (`shell/privacy`). On every page and always in the same place,
 * because the moment for it is somebody looking over a shoulder: beside the
 * search field on a phone, at the foot of the rail on a desktop.
 */

import { Icon } from "./Icon";
import { useT } from "./i18n";
import { hideAmounts, useAmountsHidden } from "./privacy";

export function AmountsToggle({ rail = false }: { rail?: boolean }) {
  const t = useT();
  const hidden = useAmountsHidden();
  const label = t(hidden ? "nav.amounts_show" : "nav.amounts_hide");
  return (
    <button
      type="button"
      className={rail ? "ag-nav-item ag-nav-amounts" : "ag-amounts"}
      title={label}
      data-news="amounts"
      aria-label={label}
      onClick={() => hideAmounts(!hidden)}
    >
      <Icon name={hidden ? "visibility_off" : "visibility"} />
      {rail ? <span className="ag-nav-label">{label}</span> : null}
    </button>
  );
}
