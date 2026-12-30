/**
 * The walkthrough, offered by hand.
 *
 * The tour auto-opens once, and after that only for a release the account has
 * not seen. This card is the entry point for everybody else, on Learn's paths
 * tab: the tour is a lesson in the app, so that is where a reader goes
 * looking for it. It sat in Settings' rail until Profile became Settings.
 *
 * Nothing here draws the tour. The shell owns it and reads `?tour=` off the
 * URL (`?tour=1` from the top, `?tour=<step id>` onto one step), which is also
 * the deep link a shared URL carries — so starting it is writing that
 * parameter and letting the shell notice.
 *
 * Under the button, how much of the app is switched on: every capability
 * `onboarding.setup_state` reports, optional ones included, as a bar and a
 * "Setup 2 of 5", off the `/onboarding` read: the same words as the chip under
 * the account's name on the Settings page, which counts the same thing. Home's start card counts
 * only the steps an account needs and words it "steps". A failed read draws
 * no bar rather than a wrong one.
 */

import { useSessionKeyHeld, withSessionKey } from "../../chat/sessionKey";
import { get } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { useRoute } from "../../shell/router";
import { progress } from "../../shell/setup";
import { useApi } from "../../shell/useApi";
import { Card } from "../../ui/Settings";

/** The one field of `GET /onboarding` this card reads. */
type Setup = { setup: Record<string, boolean> };

export function TourCard() {
  const t = useT();
  const { setParams } = useRoute();
  const onboarding = useApi(() => get<Setup>("/onboarding"), []);
  const held = useSessionKeyHeld();
  const counted =
    onboarding.state === "loaded"
      ? progress(withSessionKey(onboarding.data.setup, held))
      : null;

  const start = () => {
    // Not a navigation: the tour is a modal over this page, and the back
    // button should not have to walk through opening one.
    setParams({ tour: "1" });
  };

  return (
    <Card>
      <div className="pr-sum">
        <span className="pr-sum-t">{t("tour.launch")}</span>
        <span className="pr-sum-note">{t("tour.launch_caption")}</span>
        <button type="button" className="pr-btn pr-btn-p pr-selfstart" onClick={start}>
          {t("tour.launch_start")}
        </button>
        {onboarding.state === "loading" ? (
          // The row's room while the count is on its way.
          <div className="pr-prog pr-prog-wait" aria-hidden="true">
            <div className="pr-prog-track" />
            <span className="pr-prog-n">&nbsp;</span>
          </div>
        ) : null}
        {counted && (
          <div
            className="pr-prog"
            role="progressbar"
            aria-label={t("profile.setup_chip", {
              done: counted[0],
              total: counted[1],
            })}
            aria-valuemin={0}
            aria-valuemax={counted[1]}
            aria-valuenow={counted[0]}
          >
            <div className="pr-prog-track">
              <div
                className="pr-prog-fill"
                style={{ width: `${Math.round((counted[0] / counted[1]) * 100)}%` }}
              />
            </div>
            <span className="pr-prog-n">
              {t("profile.setup_chip", { done: counted[0], total: counted[1] })}
            </span>
          </div>
        )}
      </div>
    </Card>
  );
}
