/**
 * Import: a broker statement becoming ledger rows.
 *
 * The flow is `Importer`'s, a step per screen; this is its page.
 *
 * The layout is the design canvas's ("Importar Refactor", 1a–1c): the task in
 * the wide column, in the order it is done, and the book beside it in a rail —
 * what it holds now, the repairs it is waiting on, and the last batch with its
 * undo. The rail is read when it is needed and never pushes the task down;
 * when the page is too narrow for both it drops under the task and folds.
 *
 * The two repairs sit in that rail because a statement cannot carry what they
 * fix: splits the book never heard about (`Splits`, on request and once after
 * a commit — it prices every holding against Yahoo) and shares that only changed broker but read as
 * a sale (`Moves`, on every visit — it reads the ledger alone). Both propose;
 * neither writes until the reader names what they believe.
 *
 * The example statement is here for the same reason it is there: a reader with
 * nothing to import can still see the real thing happen, because its bytes go
 * through this very flow rather than through a route of their own.
 */

import { useState } from "react";
import { Loaded, Skeleton } from "../../shell/Layout";
import { useRoute } from "../../shell/router";
import { useSession } from "../../shell/session";
import { useApi } from "../../shell/useApi";
import { listPlatforms } from "./api";
import { Head, Importer } from "./Importer";

const noStep = () => {};

export default function Page() {
  const platforms = useApi(() => listPlatforms(), []);
  const session = useSession();
  const { go } = useRoute();
  // Somebody in the smaller app who comes back for the import gets the one
  // screen a new account gets, not the page for a book that already exists.
  // Held for the visit: the first commit ends "lite", and the screen that says
  // so must not turn into another under the reader.
  const [bring] = useState(() => session.prefs.start === "lite");
  return (
    <div className="im-page">
      <Loaded
        query={platforms}
        skeleton={
          <>
            <Head />
            <Skeleton rows={6} />
          </>
        }
      >
        {(data) =>
          data.platforms.length > 0 ? (
            <Importer
              accepts={data.accepts ?? []}
              canMail={bring ? data.can_mail : undefined}
              gate={
                bring
                  ? {
                      onStep: noStep,
                      onOpen: () => {
                        go("portfolio");
                        session.reload();
                      },
                    }
                  : undefined
              }
              platforms={data.platforms}
            />
          ) : (
            <Head />
          )
        }
      </Loaded>
    </div>
  );
}
