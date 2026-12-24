/**
 * The app of an account with no book yet: the import, and nothing around it.
 *
 * Mounted by the shell in place of a page (`shell/start`), so it opens the app
 * itself once there is something in it. A commit refreshes the session too, so
 * the gate is held (`holdGate`) while a step is on screen, or the reader would
 * lose the one that says their portfolio is saved, and the undo on it.
 */

import { Loaded, Skeleton } from "../../shell/Layout";
import { useRoute } from "../../shell/router";
import { useSession } from "../../shell/session";
import { holdGate } from "../../shell/start";
import { useApi } from "../../shell/useApi";
import { chooseStart, listPlatforms } from "./api";
import { Importer } from "./Importer";

export default function Gate() {
  const { reload } = useSession();
  const { go } = useRoute();
  const platforms = useApi(() => listPlatforms(), []);
  return (
    <div className="im-page">
      <Loaded query={platforms} skeleton={<Skeleton rows={6} />}>
        {(data) => (
          <Importer
            accepts={data.accepts ?? []}
            canMail={data.can_mail}
            gate={{
              onStep: holdGate,
              onOpen: () => {
                holdGate(false);
                go("portfolio");
                reload();
              },
              onNotYet: async (why) => {
                await chooseStart(why);
                // Somebody who invests came for companies, not for lesson one.
                go(why === "look" ? "watchlist" : "home");
                reload();
              },
            }}
            platforms={data.platforms}
          />
        )}
      </Loaded>
    </div>
  );
}
