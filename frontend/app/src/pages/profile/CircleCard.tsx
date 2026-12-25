/**
 * Share your portfolio: who may read it, and how much of it.
 *
 * The owner side of `/sharing/grants`. A person is invited by their exact
 * email — there is no search of the app's users, so nothing here can reveal who
 * has an account — and sees nothing until they accept. Each row says whether
 * they have, shows what they get, and can be changed or stopped on the spot.
 *
 * The three presets are the whole vocabulary a reader needs (percentages only,
 * everything, custom); "custom" opens the three pieces. The caveat that
 * percentages are not a guarantee — someone who already knows one of your
 * amounts can work out the rest — is said under the preset it belongs to,
 * not buried in a policy.
 */

import { useEffect, useState } from "react";
import type { Facets, Grant, LinkMade } from "../../api.gen";
import { get, send } from "../../shell/api";
import { useLang, useT } from "../../shell/i18n";
import { useApi } from "../../shell/useApi";
import {
  ALL,
  PERCENT,
  PRESETS,
  type Preset,
  errorKey,
  facetsOf,
  isAddress,
  joinLink,
  presetOf,
  seesKey,
  shortDate,
} from "../../shell/circle";
import { Icon } from "../../shell/Icon";
import { Badge } from "../../ui/Badge";
import { Card, Chips, Failure, Row, Select, Toggle } from "../../ui/Settings";

function Picker({
  preset,
  facets,
  onChange,
  disabled,
}: {
  preset: Preset;
  facets: Facets;
  onChange: (preset: Preset, facets: Facets) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const pick = (next: Preset) =>
    onChange(next, next === "custom" ? facets : facetsOf(next, facets));
  return (
    <div className="pr-circle-pick">
      <Chips
        value={preset}
        options={PRESETS}
        labelOf={(p) => t(`circle.preset_${p}`)}
        onPick={pick}
        disabled={disabled}
      />
      <p className="pr-circle-help">{t(`circle.help_${preset}`)}</p>
      {preset === "custom" && (
        <CustomFacets
          facets={facets}
          onChange={(f) => onChange("custom", f)}
          disabled={disabled}
        />
      )}
    </div>
  );
}

/** The three pieces of a hand-made cut. */
function CustomFacets({
  facets,
  onChange,
  disabled,
}: {
  facets: Facets;
  onChange: (facets: Facets) => void;
  disabled?: boolean;
}) {
  const t = useT();
  const set = (patch: Partial<Facets>) =>
    onChange(facetsOf("custom", { ...facets, ...patch }));
  return (
    <div className="pr-circle-custom">
      <Row label={t("circle.composition")} middle>
        <Chips
          value={facets.composition}
          options={["weights", "count"] as const}
          labelOf={(c) => t(`circle.comp_${c}`)}
          onPick={(composition) => set({ composition })}
          disabled={disabled}
        />
      </Row>
      <Row label={t("circle.performance")} middle>
        <Toggle
          checked={facets.performance}
          label={t("circle.performance")}
          onToggle={(performance) => set({ performance })}
          disabled={disabled || facets.composition === "count"}
        />
      </Row>
      <Row label={t("circle.amounts")} middle>
        <Toggle
          checked={facets.amounts}
          label={t("circle.amounts")}
          onToggle={(amounts) => set({ amounts })}
          disabled={disabled || facets.composition === "count"}
        />
      </Row>
    </div>
  );
}

export function CircleCard() {
  const t = useT();
  const lang = useLang();
  const [asking, setAsking] = useState<string | null>(null);
  const query = useApi(() => get<Grant[]>("/sharing/grants"), []);
  const [email, setEmail] = useState("");
  const [left, setLeft] = useState(false);
  const valid = isAddress(email);
  const wrong = left && email.trim() !== "" && !valid;
  const [preset, setPreset] = useState<Preset>("percent");
  const [facets, setFacets] = useState<Facets>(PERCENT);
  const [link, setLink] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const reload = query.state === "loaded" ? query.reload : () => undefined;
  // "Invite someone" on the shared page lands here (`#compartir`): the card is
  // far down the tab, so it is brought into view once it has its list.
  const ready = query.state === "loaded";
  useEffect(() => {
    if (!ready || window.location.hash !== "#compartir") return;
    document.getElementById("compartir")?.scrollIntoView({ block: "start" });
  }, [ready]);

  const run = (key: string, call: () => Promise<unknown>, done?: () => void) => {
    setBusy(key);
    setFailure(null);
    call().then(
      () => {
        setBusy(null);
        done?.();
        reload();
      },
      (error: unknown) => {
        setBusy(null);
        setFailure(t(errorKey(error)));
      },
    );
  };

  const invite = () =>
    run(
      "new",
      () =>
        send<Grant>("POST", "/sharing/grants", {
          email: email.trim(),
          preset,
          facets: preset === "custom" ? facets : undefined,
        }),
      () => {
        setEmail("");
        setLeft(false);
        // Sent: put the keyboard away so the new row can be seen.
        (document.activeElement as HTMLElement | null)?.blur();
      },
    );
  const makeLink = () => {
    setLink(null);
    setCopied(false);
    setBusy("link");
    setFailure(null);
    send<LinkMade>("POST", "/sharing/links", {
      preset,
      facets: preset === "custom" ? facets : undefined,
    }).then(
      (made) => {
        setBusy(null);
        setLink(joinLink(window.location.origin, made.token));
        reload();
      },
      (error: unknown) => {
        setBusy(null);
        setFailure(t(errorKey(error)));
      },
    );
  };
  const copy = () => {
    if (link === null) return;
    navigator.clipboard.writeText(link).then(
      () => setCopied(true),
      () => setCopied(false),
    );
  };
  const change = (grant: Grant, next: Preset, nextFacets: Facets) =>
    run(grant.id, () =>
      send<Grant>("PATCH", `/sharing/grants/${encodeURIComponent(grant.id)}`, {
        preset: next,
        facets: next === "custom" ? nextFacets : undefined,
      }),
    );
  const stop = (grant: Grant) =>
    run(
      grant.id,
      () => send("DELETE", `/sharing/grants/${encodeURIComponent(grant.id)}`),
      () => setAsking(null),
    );

  if (query.state === "failed" || query.state === "signed-out") return null;
  const grants = query.state === "loaded" ? query.data : [];

  const stopKey = (g: Grant) =>
    g.status === "pending"
      ? "circle.stop_pending"
      : g.status === "open"
        ? "circle.stop_open"
        : g.status === "expired"
          ? "circle.stop_expired"
          : "circle.stop";
  const subOf = (g: Grant) => {
    if (g.status === "pending") return t("circle.sub_pending");
    if (g.status === "open")
      return t("circle.sub_open", { date: shortDate(g.expires, lang) });
    if (g.status === "expired") return t("circle.sub_expired");
    return t("circle.sub_accepted", {
      date: shortDate(g.accepted ?? g.created, lang),
      sees: t(seesKey(g.facets, g.preset)),
    });
  };

  return (
    <Card id="compartir" title={t("circle.card_title")} sub={t("circle.card_sub")}>
      <div className="pr-circle">
        <p className="pr-circle-priv">
          <Icon name="lock" size={16} />
          <span>{t("circle.privacy")}</span>
        </p>
        <form
          className="pr-circle-new"
          onSubmit={(event) => {
            event.preventDefault();
            invite();
          }}
        >
          <label className="pr-circle-email">
            <span className="pr-row-lab">{t("circle.email")}</span>
            <input
              className="pr-input pr-input-wide"
              type="email"
              inputMode="email"
              autoComplete="off"
              maxLength={254}
              value={email}
              aria-invalid={wrong}
              aria-describedby={wrong ? "circle-email-err" : undefined}
              onChange={(event) => setEmail(event.target.value)}
              onBlur={() => setLeft(true)}
            />
            {wrong && (
              <span id="circle-email-err" className="pr-circle-bad" role="alert">
                {t("circle.err_address")}
              </span>
            )}
          </label>
          <span className="pr-row-lab">{t("circle.preset")}</span>
          <Picker
            preset={preset}
            facets={facets}
            disabled={busy !== null}
            onChange={(p, f) => {
              setPreset(p);
              setFacets(p === "all" ? ALL : f);
            }}
          />
          <button
            type="submit"
            // With the keyboard up, a tap that takes focus from the field drops
            // the keyboard first and the click is lost: keep the field.
            onMouseDown={(event) => event.preventDefault()}
            className="pr-btn pr-btn-p"
            disabled={busy !== null || !valid}
          >
            {t("circle.invite")}
          </button>
        </form>

        <section className="pr-circle-sec">
          <span className="pr-row-lab">{t("circle.link_title")}</span>
          <p className="pr-circle-help">{t("circle.link_help")}</p>
          {link !== null && (
            <div
              className="pr-circle-link"
              role="group"
              aria-label={t("circle.link_label")}
            >
              <span className="pr-row-lab">{t("circle.link_reveal")}</span>
              <div className="pr-circle-linkrow">
                <input
                  className="pr-input pr-input-wide"
                  readOnly
                  value={link}
                  aria-label={t("circle.link_label")}
                  onFocus={(event) => event.currentTarget.select()}
                />
                <button type="button" className="pr-btn pr-btn-p" onClick={copy}>
                  {copied ? t("circle.link_copied") : t("circle.link_copy")}
                </button>
              </div>
              <p className="pr-circle-help">{t("circle.link_note")}</p>
              <button type="button" className="pr-btn" onClick={() => setLink(null)}>
                {t("circle.link_done")}
              </button>
            </div>
          )}
          <button
            type="button"
            className="pr-btn pr-circle-linkbtn"
            disabled={busy !== null}
            onClick={makeLink}
          >
            {t("circle.make_link")}
          </button>
        </section>

        <section className="pr-circle-sec">
          <span className="pr-row-lab">
            {t("circle.access")}
            {grants.length > 0 && <span className="pr-cardcount">{grants.length}</span>}
          </span>
          {grants.length === 0 ? (
            <p className="pr-circle-help">{t("circle.none")}</p>
          ) : (
            <ul className="pr-circle-list" aria-label={t("circle.access")}>
              {grants.map((g) => {
                const who = g.viewer ?? t("circle.link_row");
                const editable = g.status === "pending" || g.status === "accepted";
                return (
                  <li className="pr-circle-row" key={g.id}>
                    <span className="pr-circle-who">
                      <b>
                        {who}
                        <Badge tone={g.status === "accepted" ? "brand" : "neutral"}>
                          {t(`circle.status_${g.status}`)}
                        </Badge>
                      </b>
                      <small>{subOf(g)}</small>
                    </span>
                    {asking === g.id ? (
                      <span
                        className="pr-circle-ask"
                        role="group"
                        aria-label={t("circle.stop")}
                      >
                        <span>
                          {g.status === "accepted"
                            ? t("circle.confirm_stop", { who })
                            : t("circle.confirm_other", { action: t(stopKey(g)) })}
                        </span>
                        <button
                          type="button"
                          className="pr-btn pr-btn-danger"
                          disabled={busy !== null}
                          onClick={() => stop(g)}
                        >
                          {t(stopKey(g))}
                        </button>
                        <button
                          type="button"
                          className="pr-btn"
                          onClick={() => setAsking(null)}
                        >
                          {t("circle.no")}
                        </button>
                      </span>
                    ) : (
                      <span className="pr-circle-acts">
                        {editable && (
                          <Select
                            value={presetOf(g.preset)}
                            options={PRESETS}
                            labelOf={(p) => t(`circle.preset_${p}`)}
                            label={t("circle.preset")}
                            disabled={busy !== null}
                            onPick={(p) =>
                              change(
                                g,
                                p,
                                p === "all"
                                  ? ALL
                                  : p === "percent"
                                    ? PERCENT
                                    : g.facets,
                              )
                            }
                          />
                        )}
                        <button
                          type="button"
                          className="pr-btn"
                          disabled={busy !== null}
                          onClick={() => setAsking(g.id)}
                        >
                          {t(stopKey(g))}
                        </button>
                      </span>
                    )}
                    {editable && g.preset === "custom" && (
                      <CustomFacets
                        facets={g.facets}
                        disabled={busy !== null}
                        onChange={(f) => change(g, "custom", f)}
                      />
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        <Failure message={failure} />
      </div>
    </Card>
  );
}
