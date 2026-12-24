/**
 * "Bring your portfolio": the one screen an account with no book sees.
 *
 * The whole app reads the reader's positions, and without them it is a menu of
 * empty pages. So until there is a book there is one thing to do and four ways
 * to do it: the file, the file later, two or three positions typed, or saying
 * there is nothing to bring yet, which opens a smaller app that does not need
 * them. No way is a dead end, and none is more than one press away.
 */

import { useState } from "react";
import { useT } from "../../shell/i18n";
import { usePhone } from "../../shell/phone";
import { useAccount } from "../../shell/session";
import { Status } from "../../ui/Status";
import { note, remind } from "./api";
import { Glyph } from "./Glyph";
import { Drop, Errors, Guide, Ways } from "./Source";
import type { SourceProps } from "./Source";
import { Choice, Choices, Step } from "./Step";

export function Bring({
  platforms,
  errors,
  onPaste,
  connect,
  canMail,
  quiet,
  onLater,
  onType,
  onNotYet,
  ...taking
}: SourceProps & {
  /** The link can be mailed, which is what "later" offers on a computer. */
  canMail: boolean;
  /** The page has just loaded: leave the focus where it is. */
  quiet: boolean;
  onLater: () => void;
  onType: () => void;
  /** "I don't invest yet". Rejects when it could not be stored. */
  onNotYet: () => Promise<void>;
}) {
  const t = useT();
  const phone = usePhone();
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const notYet = async () => {
    setBusy(true);
    setFailed(false);
    try {
      await onNotYet();
    } catch {
      setFailed(true);
      setBusy(false);
    }
  };
  return (
    <Step
      lede={t("import.rv_gate_lede")}
      quiet={quiet}
      title={t("import.rv_gate_title")}
    >
      <Drop {...taking} big label="ims-title" />
      <Errors errors={errors} />
      <Guide platforms={platforms} />
      <Choices>
        {(phone || canMail) && (
          <Choice
            onClick={onLater}
            sub={t(phone ? "import.rv_later_phone_sub" : "import.rv_later_sub")}
            title={t(phone ? "import.rv_later_phone" : "import.rv_later")}
          />
        )}
        <Choice
          onClick={onType}
          sub={t("import.rv_type_sub")}
          title={t("import.rv_type_row")}
        />
      </Choices>
      <details
        className="ims-under"
        onToggle={(event) => event.currentTarget.open && note("guide", "ways")}
      >
        <summary>
          <span>{t("import.ways")}</span>
          <Glyph name="down" />
        </summary>
        <div className="ims-under-body">
          <Ways connect={connect} onPaste={onPaste} />
        </div>
      </details>
      <button
        className="ims-quiet"
        disabled={busy}
        onClick={() => void notYet()}
        type="button"
      >
        {t("import.rv_not_yet")}
      </button>
      {failed && (
        <p className="ims-problem" role="alert">
          {t("common.failed")}
        </p>
      )}
    </Step>
  );
}

/** "I don't have it here": the link, waiting where the statement is. */
export function Later({
  canMail,
  onBack,
  onType,
}: {
  canMail: boolean;
  onBack: () => void;
  onType: () => void;
}) {
  const t = useT();
  const phone = usePhone();
  const { email } = useAccount();
  const [state, setState] = useState<"idle" | "busy" | "sent" | "failed">("idle");
  const mail = async () => {
    setState("busy");
    try {
      setState((await remind()) ? "sent" : "failed");
    } catch {
      setState("failed");
    }
  };
  return (
    <Step
      lede={t(phone ? "import.rv_later_lede_phone" : "import.rv_later_lede")}
      onBack={onBack}
      title={t(phone ? "import.rv_later_title_phone" : "import.rv_later_title")}
    >
      {phone && <p className="ims-url">{window.location.host}</p>}
      {canMail && email && (
        <div aria-live="polite" className="ims-part">
          {state === "sent" ? (
            <p className="ims-ok">
              {t("import.rv_later_sent", { email })}{" "}
              <span className="ims-note">{t("import.rv_later_spam")}</span>
            </p>
          ) : (
            <>
              <button
                className="ims-go"
                disabled={state === "busy"}
                onClick={() => void mail()}
                type="button"
              >
                {t("import.rv_later_send")}
              </button>
              <p className="ims-note">{t("import.rv_later_once", { email })}</p>
            </>
          )}
          {state === "busy" && <Status label={t("import.rv_later_sending")} />}
          {state === "failed" && (
            <p className="ims-problem">{t("import.rv_later_failed")}</p>
          )}
        </div>
      )}
      <Choices>
        <Choice
          onClick={onType}
          sub={t("import.rv_later_type_sub")}
          title={t("import.rv_type_row")}
        />
      </Choices>
    </Step>
  );
}
