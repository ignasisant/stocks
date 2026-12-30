/**
 * The chrome of an account with no book yet: the mark, the account, one page.
 *
 * No menu, because every entry on it would open on an empty screen, and none
 * of the prompts that hang off the full shell (`Layout`), which would talk over
 * the one thing there is to do. What stays is what the reader may need however
 * little of the app they have seen: their account, a way to report a problem,
 * and an answer somebody shared with them.
 */

import { lazy, Suspense, useState } from "react";
import type { ReactNode } from "react";
import logoUrl from "../../../../src/stocks/web/assets/mybrainstock-icon.svg?url";
import logoLightUrl from "../../../../src/stocks/web/assets/mybrainstock-icon-light.svg?url";
import { NumPad } from "../ui/NumPad";
import { Toaster } from "../ui/Toaster";
import { AmbientLight } from "./ambient";
import { BringBar, SharedBar } from "./Bring";
import { Feedback } from "./Feedback";
import { Icon } from "./Icon";
import { useT } from "./i18n";
import { MAIN_ID, SkipLink, useDevice } from "./Layout";
import { ActivityBanner } from "./Loading";
import { Link, useRoute } from "./router";
import { useSession } from "./session";
import { screenAt } from "./start";
import { useResolvedTheme } from "./themeMode";

const Tour = lazy(() => import("./Tour").then((m) => ({ default: m.Tour })));

export function Bare({
  children,
  drawer,
}: {
  children: ReactNode;
  /** The assistant, for a reader who came to read an answer shared with them. */
  drawer: ReactNode;
}) {
  const t = useT();
  const { page, params, pending } = useRoute();
  const { prefs } = useSession();
  const theme = useResolvedTheme();
  useDevice();
  // The drawer takes the parameter off the address once the answer is read,
  // and has to outlive it to be shut.
  const [shared] = useState(() => params.has("share"));
  // The guided tour walks the menu, which is not here; the wizard is.
  const asked = params.get("tour");
  const through = screenAt(prefs.start, page, params) === "page";
  return (
    <div className="ag-shell ag-bare">
      <SkipLink />
      <AmbientLight />
      <main
        aria-busy={pending || undefined}
        className="ag-main"
        id={MAIN_ID}
        tabIndex={-1}
      >
        <header className="ag-bare-top">
          <Link className="ag-bare-brand" label="MyBrainStock" page="home">
            <img
              alt=""
              height={28}
              src={theme === "light" ? logoLightUrl : logoUrl}
              width={28}
            />
            <span>MyBrainStock</span>
          </Link>
          <div className="ag-bare-acts">
            <Feedback />
            <Link className="ag-bare-act" page="profile">
              <Icon name="account_circle" size={20} />
              <span>{t("nav.account")}</span>
            </Link>
          </div>
        </header>
        {through ? <BringBar /> : <SharedBar />}
        {(!asked || asked === "welcome") && (
          <Suspense fallback={null}>
            <Tour />
          </Suspense>
        )}
        {children}
      </main>
      {shared && drawer}
      <ActivityBanner />
      <Toaster />
      <NumPad />
    </div>
  );
}
