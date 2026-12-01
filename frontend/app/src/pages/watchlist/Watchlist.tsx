/**
 * Watchlist — the names a reader follows, as a page of its own.
 *
 * It was a tab of Profile, where it sat between settings it has nothing to do
 * with; it is a market list, so it lives under Market. The editor is
 * `./Editor`, on the settings card kit (`ui/Settings`); `router.MOVED` still
 * lands `/profile?tab=watch` here.
 */

import { get } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { useGuest } from "../../shell/session";
import { useApi } from "../../shell/useApi";
import { SignInWall } from "../../shell/guest";
import { Watchlist } from "./Editor";
import type { Listing } from "./Editor";

export default function Page() {
  // A guest has no list to edit; the wall is the offer to make one.
  if (useGuest()) return <SignInWall text="common.sign_in" />;
  return <List />;
}

function List() {
  const t = useT();
  const listing = useApi(() => get<Listing>("/watchlist"), []);
  return (
    <>
      <header className="pr-head">
        <h1 className="pr-title">{t("nav.watchlist")}</h1>
        {/* Nothing here has a Save button, so the page has to say so. The
            list's caption says it too, but an empty list has no caption. */}
        <span className="pr-savehint">{t("profile.saves_instantly")}</span>
      </header>
      <Watchlist query={listing} />
    </>
  );
}
