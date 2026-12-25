/**
 * Step one: the statement, and nothing else asked first.
 *
 * No broker to pick: every parser and the model check the file, so it says
 * whose it is (`ReadAs` shows the reading and lets the reader overrule it).
 * Brokers appear only folded under "where do I get my statement", as a help
 * for a reader who has none yet. Under the drop zone, the other ways in
 * (the paste box for a browser that will not hand over a file, the assistant
 * for a statement no parser here reads), then apart from them the wipe, which
 * has to be decided before the preview is read, not after.
 *
 * The handlers are the page's (`Import.tsx`), because the staged file is the
 * preview's identity; this only draws them.
 */

import { useState } from "react";
import type { ChangeEvent, DragEvent, FocusEvent, ReactNode, RefObject } from "react";
import { readDraft, writeDraft } from "../../shell/draft";
import { useT } from "../../shell/i18n";
import { MAX_BYTES, acceptOf } from "./api";
import { note } from "./api";
import type { Platform } from "./api";
import { Eyebrow } from "./Card";
import { Glyph } from "./Glyph";
import { platformHint, platformLabel } from "./text";
import { Way } from "./Way";

/** The session key the pasted text waits under until read in. */
export const PASTE_DRAFT = "import-paste";

/** What takes a file, whichever screen offers it. */
export type Taking = {
  /** Every extension a statement can arrive as. */
  accepts: string[];
  /** A file is held over the zone, which lights it up as a target. */
  dragging: boolean;
  onDragging: (over: boolean) => void;
  onPick: (event: ChangeEvent<HTMLInputElement>) => void;
  onDrop: (event: DragEvent<HTMLLabelElement>) => void;
  file: RefObject<HTMLInputElement | null>;
};

export type SourceProps = Taking & {
  platforms: Platform[];
  onPaste: (event: FocusEvent<HTMLTextAreaElement>) => void;
  /** What went wrong reading the statement, one sentence each. */
  errors: string[];
  /** The same statement, read in the assistant instead (`ToAssistant`). */
  assistant?: ReactNode;
  /** A broker read through its API instead of a file (`Trading212`). */
  connect?: ReactNode;
};

export function Source({
  platforms,
  onPaste,
  errors,
  wipe,
  assistant,
  connect,
  ...taking
}: SourceProps & {
  /** The wipe's tick and, once ticked, its confirmation. */
  wipe: ReactNode;
}) {
  const t = useT();
  return (
    <section aria-labelledby="im-file-label" className="im-card im-source">
      <div className="im-block">
        <Eyebrow id="im-file-label">{t("import.step_statement")}</Eyebrow>
        <Drop {...taking} label="im-file-label" />
        <Errors errors={errors} />
        <Guide platforms={platforms} />
        <p className="im-eyebrow im-ways-label" id="im-ways-label">
          {t("import.ways")}
        </p>
        <Ways assistant={assistant} connect={connect} onPaste={onPaste} />
        {wipe}
      </div>
    </section>
  );
}

/** The drop zone. `big` is the one thing its screen is for: the button fills it. */
export function Drop({
  accepts,
  dragging,
  onDragging,
  onPick,
  onDrop,
  file,
  label,
  big = false,
}: Taking & {
  /** The id of what names the field. */
  label: string;
  big?: boolean;
}) {
  const t = useT();
  const types = accepts.map((kind) => kind.toUpperCase()).join(", ");
  const cap = big
    ? t("import.rv_gate_cap")
    : t("import.drop_caption", { cap: MAX_BYTES / (1024 * 1024), types });
  return (
    <label
      className={["im-drop", dragging ? "im-drop-on" : "", big ? "im-drop-big" : ""]
        .filter(Boolean)
        .join(" ")}
      data-tour="import"
      onDragEnter={(event) => {
        event.preventDefault();
        onDragging(true);
      }}
      onDragLeave={(event) => {
        // Leaving for a child of the zone is not leaving the zone.
        if (!event.currentTarget.contains(event.relatedTarget as Node | null))
          onDragging(false);
      }}
      onDragOver={(event) => event.preventDefault()}
      onDrop={onDrop}
    >
      <input
        accept={acceptOf(accepts)}
        aria-describedby="im-file-cap"
        aria-labelledby={label}
        className="im-file"
        id="im-file"
        onChange={onPick}
        ref={file}
        type="file"
      />
      <span aria-hidden="true" className="im-drop-icon">
        <Glyph name="file" />
      </span>
      <span className="im-drop-text">
        <span className="im-drop-title">
          {dragging ? (
            t("import.drop_release")
          ) : (
            <span className="im-drop-dnd">{t("import.drop_title")}</span>
          )}
        </span>
        <span className="im-drop-cap" id="im-file-cap">
          {cap}
        </span>
      </span>
      <span aria-hidden="true" className="im-btn im-btn-outline im-drop-btn">
        <span className="im-drop-browse">{t("import.drop_browse")}</span>
        <span className="im-drop-pick">{t("import.drop_pick")}</span>
      </span>
    </label>
  );
}

export function Errors({ errors }: { errors: string[] }) {
  if (errors.length === 0) return null;
  return (
    <ul className="im-errors" role="alert">
      {errors.map((error) => (
        <li key={error}>{error}</li>
      ))}
    </ul>
  );
}

/** The ways in that are not a file picked from this device. */
export function Ways({
  onPaste,
  assistant,
  connect,
}: Pick<SourceProps, "onPaste" | "assistant" | "connect">) {
  const t = useT();
  const [pasting, setPasting] = useState(false);
  return (
    <div aria-label={t("import.ways")} className="im-ways" role="group">
      {/* The second door into the same pipeline, for a reader whose browser
              will not hand over a file at all: a managed device can switch
              file dialogs off outright, and that reaches the app as "no file". */}
      <Way
        aria-controls="im-paste-body"
        aria-expanded={pasting}
        icon="paste"
        onClick={() => {
          if (!pasting) note("paste");
          setPasting((open) => !open);
        }}
        sub={t("import.paste_sub")}
        title={t("import.paste_expander")}
        trail="down"
      />
      {connect}
      {assistant}
      {/* Hidden rather than unmounted, so closing it keeps what was pasted.
              Below both tiles on a wide card, right under its own on a narrow
              one (the CSS orders it). */}
      <div className="im-paste-body" hidden={!pasting} id="im-paste-body">
        <p className="im-fine">{t("import.paste_caption")}</p>
        <label className="im-label" htmlFor="im-paste">
          {t("import.paste_label_any")}
        </label>
        {/* No button: the text area commits on blur. */}
        <textarea
          className="im-paste"
          id="im-paste"
          // Kept for the tab until it is read in (`shell/draft.ts`).
          defaultValue={readDraft<string>(PASTE_DRAFT) ?? ""}
          onChange={(event) => writeDraft(PASTE_DRAFT, event.target.value)}
          onBlur={onPaste}
          placeholder={t("import.paste_placeholder")}
          rows={8}
        />
      </div>
    </div>
  );
}

/**
 * Where to get a statement, folded: broker chips and numbered steps for the
 * reader who has no file yet. Choosing a chip only changes the steps shown —
 * it never touches how the file is read.
 */
export function Guide({ platforms }: { platforms: Platform[] }) {
  const t = useT();
  const [shown, setShown] = useState<string | null>(null);
  const entry = platforms.find((e) => e.key === shown) ?? null;
  const key = entry ? `import.guide_${entry.key}` : "";
  return (
    <details
      className="im-where"
      onToggle={(event) => {
        if (event.currentTarget.open) note("guide");
      }}
    >
      <summary>
        <span>{t("import.where_title")}</span>
        <Glyph name="down" />
      </summary>
      <div aria-label={t("import.where_title")} className="im-chips" role="group">
        {platforms.map((p) => (
          <button
            aria-pressed={p.key === shown}
            className={p.key === shown ? "im-chip im-chip-on" : "im-chip"}
            key={p.key}
            onClick={() => {
              if (p.key !== shown) note("guide_broker", p.key);
              setShown(p.key === shown ? null : p.key);
            }}
            type="button"
          >
            <span aria-hidden="true" className="im-chip-mark">
              {p.label.charAt(0).toUpperCase()}
              {p.logo ? (
                <img
                  alt=""
                  height={22}
                  loading="lazy"
                  onError={(event) => {
                    event.currentTarget.style.display = "none";
                  }}
                  src={p.logo}
                  width={22}
                />
              ) : null}
            </span>
            {platformLabel(t, p)}
          </button>
        ))}
      </div>
      {entry &&
        (t.has(key) ? (
          <div className="im-guide">
            <p className="im-guide-title">
              {t("import.guide_title", { platform: platformLabel(t, entry) })}
            </p>
            <ol className="im-guide-steps">
              {t(key)
                .split("|")
                .map((step) => (
                  <li key={step}>{step}</li>
                ))}
            </ol>
          </div>
        ) : (
          <p className="im-fine">{platformHint(t, entry)}</p>
        ))}
      <p className="im-fine">{t("import.where_other")}</p>
    </details>
  );
}
