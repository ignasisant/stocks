/**
 * The first-login wizard: a full screen of its own, one question at a time,
 * every one skippable — like an installer, not a pop-up.
 *
 * It covers the whole page and has no way out by a stray click or Escape: a
 * pop-up that closes when its backdrop is touched tells a newcomer it does not
 * matter, and what it asks is what the assistant and the tax tab run on. The
 * only exits are each screen's small "skip" and the header's "skip setup".
 *
 * Every screen reports itself (`POST /onboarding/wizard`: shown, answered,
 * skipped, finished) with a closed answer token, never free text, so
 * `stocks logs wizard` can say who answers, who skips, where they stop, and
 * who the audience is (language, residence, whether they use an AI).
 *
 * It starts with language (applied live) and tax residence. Then it does two
 * jobs a newcomer would otherwise meet as forms. First, what an AI
 * the reader already uses knows about them: which AI, its summary pasted here,
 * reviewed line by line and saved as separate memories
 * (`/chat/memories/import`), then the connector set up in its own app so it
 * keeps reading the book from then on. Pasting comes first: it works for every
 * AI and every plan, and the reader is already there with the AI open when the
 * connector screen asks for one more trip to its settings. Then the investor profile the
 * assistant reads in every answer (`PUT /profile`): risk, horizon, interests,
 * rules, notes. The same profile the Profile page and the daily nudge edit.
 *
 * Shown on the first load the card surface decides (`Tour.firstLoad`), and
 * owed until it is answered: the account is stamped when the last screen is
 * reached — every question answered or skipped, or "skip setup" — not when
 * it opens (`onFinished`). A reload half-way brings it back on the screen it
 * was left on, with what was already picked (`welcomeKeep.ts`). It ends on
 * the two ways on, and takes neither by itself: the import, which is the
 * point, and the section guide (`onTour`).
 *
 * An account whose first screen is the import (`prefs.start`) gets the short
 * run: language, name, residence, where it heard of the app, and out.
 */

import { ConnectorOutcome } from "./ConnectorOutcome";
import { useEffect, useRef, useState } from "react";

import { LANGUAGE_FLAGS, LANGUAGES } from "../pages/profile/data";
import type { Jurisdictions } from "../pages/profile/data";
import { useSettings } from "../pages/profile/prefs";
import { AiLogo } from "./aiLogos";
import { get, send } from "./api";
import { useLang, useT } from "./i18n";
import {
  loadProfileOptions,
  NOTES_MAX,
  optionKey,
  type ProfileOptions,
  saveProfile,
  toggled,
} from "./investorProfile";
import { canonical } from "./pages";
import { useRoute } from "./router";
import { landing } from "./Tour";
import { useSession } from "./session";
import { useDialog } from "./useDialog";
import { useExitGhost } from "./useSheet";
import { readKept, writeKept } from "./welcomeKeep";

type Target = {
  id: string;
  path: string | null;
  params: Record<string, string>;
  session: Record<string, string>;
};

type Id =
  | "lang"
  | "you"
  | "residence"
  | "source"
  | "ai"
  | "which"
  | "connect"
  | "memo"
  | "review"
  | "risk"
  | "horizon"
  | "knowledge"
  | "focus"
  | "constraints"
  | "notes"
  | "done";

/** The oldest birth date the server takes. */
const OLDEST_BIRTH = "1900-01-01";

/** Where a newcomer heard of the app; the server keeps the pick
 *  (`onboarding.HEARD_FROM`). */
const SOURCES = [
  "friend",
  "search",
  "ai",
  "tiktok",
  "instagram",
  "youtube",
  "x",
  "forum",
  "other",
] as const;

/** The AIs asked about. Only the first two have a connector menu to walk through. */
const AIS = ["claude", "chatgpt", "gemini", "other"] as const;
const CONNECTABLE = new Set<string>(["claude", "chatgpt"]);

/**
 * Where an AI's connector settings open directly, so step one does not hang on
 * menu names that the AI's maker renames now and then.
 */
const CONNECTORS_AT: Partial<Record<string, string>> = {
  claude: "https://claude.ai/customize/connectors",
  chatgpt: "https://chatgpt.com/plugins",
};

/** Interests, grouped as the Profile page offers them; an offered area this
 *  table does not know lands under "assets" rather than vanishing. */
const GROUPS: [string, string[]][] = [
  [
    "sectors",
    ["tech", "ai", "semis", "health", "energy", "fin", "consumer", "realestate"],
  ],
  ["style", ["growth", "dividends_value", "small"]],
  ["markets", ["us", "eu", "em"]],
  ["assets", ["etf", "crypto", "commod"]],
];

type Connections = {
  url: string | null;
  connections: { id: string; created: string }[];
};

/**
 * A grant this recent counts as made from the step even when it is already in
 * the step's first answer: the app reloads after two minutes away, about as
 * long as the trip to the other app takes, and the step reopens on its return.
 */
const FRESH_MS = 15 * 60_000;
type Statement = { text: string; kind: string };
type Preview = { statements: Statement[]; over: number; room: number };

/**
 * Tell the log what happened on a screen (`stocks logs wizard`). Fire and
 * forget: a failed note must never stand between a newcomer and the next
 * screen. `value` is a closed token — a code, `yes`, an option — never text
 * the reader typed or pasted.
 */
function note(
  step: string,
  action: "shown" | "answered" | "skipped" | "finished",
  since: number,
  value?: string,
): void {
  const ms = action === "shown" ? undefined : Math.max(0, Date.now() - since);
  send<void>(
    "POST",
    "/onboarding/wizard",
    { step, action, value, ms },
    { touches: [] },
  ).catch(() => undefined);
}

/** Milliseconds between asks while the other AI is still connecting. */
const POLL_MS = 4000;

/** The connector's address and who is connected, asked again while `active`. */
function useConnector(active: boolean): Connections | null {
  const [data, setData] = useState<Connections | null>(null);
  useEffect(() => {
    if (!active && data) return;
    let live = true;
    const ask = () =>
      get<Connections>("/connections").then(
        (answer) => {
          if (live) setData(answer);
        },
        () => undefined,
      );
    void ask();
    if (!active) return () => void (live = false);
    const timer = setInterval(() => {
      if (document.visibilityState === "visible") void ask();
    }, POLL_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
    // `data` only gates the first ask; re-running on it would poll in a loop.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [active]);
  return data;
}

function CopyLine({
  text,
  label,
  wrap,
  onCopied,
}: {
  text: string;
  label: string;
  wrap?: boolean;
  onCopied?: () => void;
}) {
  const t = useT();
  const [done, setDone] = useState(false);
  useEffect(() => {
    if (!done) return;
    const timer = setTimeout(() => setDone(false), 2000);
    return () => clearTimeout(timer);
  }, [done]);
  return (
    <div className="ag-welcome-copy">
      <code className={wrap ? "ag-welcome-code ag-wz-wrap" : "ag-welcome-code"}>
        {text}
      </code>
      <button
        type="button"
        className="ag-tour-quiet"
        aria-label={label}
        onClick={() =>
          void navigator.clipboard?.writeText(text).then(
            () => {
              setDone(true);
              onCopied?.();
            },
            () => undefined,
          )
        }
      >
        {done ? t("tour.wz_copied") : t("tour.wz_copy")}
      </button>
    </div>
  );
}

/** A big card: one answer to pick, with an optional mark and a second line. */
function Card({
  on,
  onPick,
  title,
  line,
  mark,
}: {
  on: boolean;
  onPick: () => void;
  title: string;
  line?: string;
  mark?: React.ReactNode;
}) {
  return (
    <button
      type="button"
      className={on ? "ag-wz-card ag-wz-on" : "ag-wz-card"}
      aria-pressed={on}
      onClick={onPick}
    >
      {mark ? <span className="ag-wz-mark">{mark}</span> : null}
      <span className="ag-wz-ct">
        <span className="ag-wz-ctitle">{title}</span>
        {line ? <span className="ag-wz-cline">{line}</span> : null}
      </span>
    </button>
  );
}

const IDS: ReadonlySet<string> = new Set<Id>([
  "lang",
  "you",
  "residence",
  "source",
  "ai",
  "which",
  "connect",
  "memo",
  "review",
  "risk",
  "horizon",
  "knowledge",
  "focus",
  "constraints",
  "notes",
]);

/** What a new account is asked before its import. */
const SHORT: readonly Id[] = ["lang", "you", "residence", "source"];

/** The screen a kept place reopens on. The review needs the summary it was
 *  reviewing, which is not kept, so it reopens on the paste. */
function resumeAt(at: string | undefined): Id {
  if (!at || !IDS.has(at)) return "lang";
  return at === "review" ? "memo" : (at as Id);
}

export function Welcome({
  steps,
  onClose,
  onTour,
  onFinished,
}: {
  steps: Target[];
  onClose: () => void;
  /** "Look round": the section guide, from its first stop. */
  onTour: () => void;
  /**
   * The first run reached its last screen: answered through or skipped whole.
   * Given only for the account's own first run — a replay (`?tour=welcome`)
   * neither stamps nor keeps its place.
   */
  onFinished?: () => void;
}) {
  const t = useT();
  const scrim = useRef<HTMLDivElement>(null);
  const card = useRef<HTMLDivElement>(null);
  useExitGhost(scrim);
  useDialog(card);
  const { go } = useRoute();
  const lang = useLang();
  const settings = useSettings(t("tour.wz_failed"));
  const session = useSession();

  const firstRun = onFinished !== undefined;
  // A new account answers four questions and lands on its import. How it
  // invests is asked later, a question a day (`ProfilePrompt`), once there is a
  // book for the answers to be about.
  const [short] = useState(() => firstRun && session.prefs.start === "gate");
  // A place the short run does not have was left by another, longer one on this
  // device: neither its question nor its answers are this account's.
  const [kept0] = useState(() => {
    const left = firstRun ? readKept() : null;
    return short && left && !SHORT.includes(resumeAt(left.at)) ? null : left;
  });
  const [at, setAt] = useState<Id>(() => resumeAt(kept0?.at));
  const [places, setPlaces] = useState<Jurisdictions | null>(null);
  const [home, setHome] = useState<string | null>(settings.prefs.tax_residence);
  const [name, setName] = useState(
    kept0?.name ?? settings.prefs.display_name ?? session.me.name ?? "",
  );
  const [birth, setBirth] = useState(kept0?.birth ?? settings.prefs.birth_date ?? "");
  const [source, setSource] = useState(kept0?.source ?? "");
  const [uses, setUses] = useState<boolean | null>(kept0?.uses ?? null);
  const [which, setWhich] = useState(kept0?.which ?? "");
  const [memo, setMemo] = useState("");
  const [found, setFound] = useState<Preview | null>(null);
  const [off, setOff] = useState<number[]>([]);
  const [risk, setRisk] = useState(kept0?.risk ?? "");
  const [horizon, setHorizon] = useState(kept0?.horizon ?? "");
  const [knowledge, setKnowledge] = useState(kept0?.knowledge ?? "");
  const [focus, setFocus] = useState<string[]>(kept0?.focus ?? []);
  const [constraints, setConstraints] = useState<string[]>(kept0?.constraints ?? []);
  const [notes, setNotes] = useState(kept0?.notes ?? "");
  const [options, setOptions] = useState<ProfileOptions | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [saved, setSaved] = useState(0);

  const connector = useConnector(at === "connect");
  // The grants already there when the step opened: only one made since (or
  // just now, see `FRESH_MS`) says "connected", or an earlier Codex grant would
  // pass for Claude.
  const [before, setBefore] = useState<Set<string> | null>(null);
  const [urlCopied, setUrlCopied] = useState(false);
  useEffect(() => {
    if (at === "connect" && connector && !before) {
      setBefore(new Set(connector.connections.map((c) => c.id)));
    }
  }, [at, connector, before]);
  const connected =
    before !== null &&
    (connector?.connections ?? []).some(
      (c) => !before.has(c.id) || Date.now() - Date.parse(c.created) < FRESH_MS,
    );
  const hasConnect = CONNECTABLE.has(which) && Boolean(connector?.url);
  const ai = which ? t(`tour.wz_ai_${which}`) : "";
  const shown = found ? found.statements : [];
  const kept = shown.filter((_, k) => !off.includes(k));

  useEffect(() => {
    loadProfileOptions().then(setOptions, () => undefined);
    get<Jurisdictions>("/jurisdictions").then(setPlaces, () => undefined);
  }, []);

  // When the screen opened, so a note can say how long it was looked at.
  const since = useRef(Date.now());
  useEffect(() => {
    since.current = Date.now();
    note(at, "shown", since.current);
  }, [at]);
  const answered = (value?: string) => note(at, "answered", since.current, value);

  // The first run keeps its place for a reload, and is answered — stamped,
  // and its place forgotten — the moment it reaches the last screen.
  const finishedRef = useRef(false);
  const latestFinished = useRef(onFinished);
  latestFinished.current = onFinished;
  const latestClose = useRef(onClose);
  latestClose.current = onClose;
  useEffect(() => {
    if (!firstRun) return;
    if (at === "done") {
      writeKept(null);
      if (!finishedRef.current) {
        finishedRef.current = true;
        latestFinished.current?.();
      }
      if (short) latestClose.current();
      return;
    }
    writeKept({
      at,
      name,
      birth,
      source,
      uses,
      which,
      risk,
      horizon,
      knowledge,
      focus,
      constraints,
      notes,
    });
  }, [
    firstRun,
    short,
    at,
    name,
    birth,
    source,
    uses,
    which,
    risk,
    horizon,
    knowledge,
    focus,
    constraints,
    notes,
  ]);
  const skipped = () => note(at, "skipped", since.current);

  /** The screens this reader will see, in order; "done" is not counted. */
  const seq = (): Id[] => {
    if (short) return [...SHORT];
    const ai: Id[] = !uses
      ? []
      : [
          "which",
          "memo",
          ...(shown.length ? (["review"] as Id[]) : []),
          ...(hasConnect ? (["connect"] as Id[]) : []),
        ];
    return [
      "lang",
      "you",
      "residence",
      // Asked on the first run only: a replay must not overwrite the answer.
      ...(firstRun ? (["source"] as Id[]) : []),
      "ai",
      ...ai,
      "risk",
      "horizon",
      "knowledge",
      "focus",
      "constraints",
      "notes",
    ];
  };
  const order = seq();
  const index = Math.max(0, order.indexOf(at));

  const move = (to: Id) => {
    setFailed(false);
    setAt(to);
  };
  const next = () => move(order[index + 1] ?? "done");
  const back = () => move(order[index - 1] ?? "lang");
  /** The AI part ends here, whatever was done in it. */
  const toProfile = () => move("risk");
  /** Past the summary, pasted or not: the connector if this AI has one. */
  const afterMemo = () => move(hasConnect ? "connect" : "risk");

  const target = steps.find((s) => s.id === "import");
  const importNow =
    target && target.path !== null
      ? () => {
          onClose();
          go(canonical(target.path ?? ""), landing(target));
        }
      : null;

  const today = new Date().toLocaleDateString("sv-SE"); // local YYYY-MM-DD
  const badBirth = birth !== "" && (birth < OLDEST_BIRTH || birth > today);

  // Something to store, or something stored to clear.
  const youToSave = Boolean(
    name.trim() || birth || settings.prefs.display_name || settings.prefs.birth_date,
  );

  function saveYou() {
    setBusy(true);
    setFailed(false);
    send("PATCH", "/prefs", {
      display_name: name.trim() || null,
      birth_date: birth || null,
    })
      .then(() => {
        // Which fields, never what was typed: the step log is not for that.
        answered(name.trim() && birth ? "both" : birth ? "birth" : "name");
        session.reload();
        next();
      })
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  }

  function review() {
    setBusy(true);
    setFailed(false);
    send("POST", "/chat/memories/import/preview", { text: memo.trim() })
      .then((answer) => {
        setFound(answer);
        setOff([]);
        answered(String(answer.statements.length));
        // Nothing worth keeping in what was pasted: straight on, not an empty list.
        if (answer.statements.length) setAt("review");
        else afterMemo();
      })
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  }

  function keep() {
    setBusy(true);
    setFailed(false);
    send("POST", "/chat/memories/import", {
      statements: kept.map((s) => s.text),
    })
      .then((done) => {
        setSaved(done.added + done.updated);
        answered(String(kept.length));
        afterMemo();
      })
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  }

  const anyProfile = () =>
    risk || horizon || knowledge || focus.length || constraints.length || notes.trim();

  /** The last question's two buttons: both store the questions before it.
   *  Skipping leaves out the note alone, not the answers already given. */
  function finish(text: string) {
    if (text.trim()) answered("text");
    else skipped();
    const picked = risk || horizon || knowledge || focus.length || constraints.length;
    if (!picked && !text.trim()) return move("done");
    setBusy(true);
    setFailed(false);
    saveProfile({ risk, horizon, knowledge, focus, constraints, notes: text })
      .then(() => setAt("done"))
      .catch(() => setFailed(true))
      .finally(() => setBusy(false));
  }

  /** The header's way out of the rest. What was already picked is still kept. */
  function skipAll() {
    note("all", "skipped", since.current, at);
    if (!anyProfile()) return move("done");
    saveProfile({ risk, horizon, knowledge, focus, constraints, notes }).catch(
      () => undefined,
    );
    move("done");
  }

  const heading: Record<Id, string> = {
    lang: t("tour.wz_lang_q"),
    you: t("tour.wz_you_q"),
    residence: t("tour.wz_residence_q"),
    source: t("tour.wz_source_q"),
    ai: t("tour.wz_ai_q"),
    which: t("tour.wz_which_q"),
    connect: t("tour.wz_connect_h", { ai }),
    memo: t("tour.wz_memo_h", { ai }),
    review: t("tour.wz_review_h"),
    risk: t("tour.wz_risk_q"),
    horizon: t("tour.wz_horizon_q"),
    knowledge: t("tour.wz_knowledge_q"),
    focus: t("tour.wz_focus_q"),
    constraints: t("tour.wz_constraints_q"),
    notes: t("tour.wz_notes_q"),
    done: t("tour.wz_done_h"),
  };
  const sub: Partial<Record<Id, string>> = {
    lang: t("tour.wz_lang_sub"),
    you: t("tour.wz_you_sub"),
    residence: t("tour.wz_residence_sub"),
    source: t("tour.wz_source_sub"),
    ai: t("tour.wz_ai_sub"),
    which: t("tour.wz_which_sub"),
    connect: t("tour.wz_connect_sub", { ai }),
    memo: t("tour.wz_memo_sub"),
    review: t("tour.wz_review_sub"),
    risk: t("tour.wz_risk_sub"),
    horizon: t("tour.wz_horizon_sub"),
    knowledge: t("tour.wz_knowledge_sub"),
    focus: t("tour.wz_focus_sub"),
    constraints: t("tour.wz_constraints_sub"),
    notes: t("tour.wz_notes_sub"),
    done: saved ? t("tour.wz_done_saved", { n: saved }) : t("tour.wz_done_sub"),
  };

  const area = (name: string) => t(optionKey("focus", name));
  const offered = options?.focus ?? [];
  const known = new Set(GROUPS.flatMap(([, list]) => list));
  const stray = offered.filter((o) => !known.has(o));
  const groups = GROUPS.map(
    ([g, list]) =>
      [
        g,
        [...list, ...(g === "assets" ? stray : [])].filter((o) => offered.includes(o)),
      ] as const,
  );

  let body: React.ReactNode = null;
  let foot: React.ReactNode = null;
  const skipAi = (
    <button
      type="button"
      className="ag-tour-quiet"
      onClick={() => {
        skipped();
        toProfile();
      }}
    >
      {t("tour.wz_skip")}
    </button>
  );
  /** Skipping the summary or its review still leaves the connector. */
  const skipMemo = (
    <button
      type="button"
      className="ag-tour-quiet"
      onClick={() => {
        skipped();
        afterMemo();
      }}
    >
      {t("tour.wz_skip")}
    </button>
  );
  const skip = (
    <button
      type="button"
      className="ag-tour-quiet"
      onClick={() => {
        skipped();
        next();
      }}
    >
      {t("tour.wz_skip")}
    </button>
  );
  const cta = (label: string, onClick: () => void, disabled = false) => (
    <button
      type="button"
      className="ag-tour-cta"
      disabled={disabled || busy}
      onClick={onClick}
    >
      {label}
    </button>
  );
  const err = failed ? (
    <p className="ag-wz-err" role="alert">
      {t("tour.wz_failed")}
    </p>
  ) : null;

  if (at === "lang") {
    body = (
      <div className="ag-wz-grid">
        {Object.entries(LANGUAGES).map(([code, name]) => (
          <Card
            key={code}
            on={lang === code}
            onPick={() => {
              answered(code);
              if (code !== lang) settings.save("language", code);
              next();
            }}
            title={name}
            mark={LANGUAGE_FLAGS[code]}
          />
        ))}
      </div>
    );
    foot = skip;
  } else if (at === "you") {
    body = (
      <form
        id="ag-wz-you"
        className="ag-wz-fields"
        onSubmit={(event) => {
          event.preventDefault();
          if (!busy && !badBirth && youToSave) saveYou();
        }}
      >
        <label>
          <span>{t("tour.wz_you_name")}</span>
          <input
            className="ag-wz-text"
            type="text"
            autoComplete="name"
            maxLength={60}
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
        <label>
          <span>{t("tour.wz_you_birth")}</span>
          <input
            className="ag-wz-text"
            type="date"
            autoComplete="bday"
            min={OLDEST_BIRTH}
            max={today}
            value={birth}
            onChange={(event) => setBirth(event.target.value)}
          />
        </label>
        {badBirth && (
          <p className="ag-wz-err" role="alert">
            {t("tour.wz_you_birth_bad")}
          </p>
        )}
        {err}
      </form>
    );
    foot = (
      <>
        {skip}
        <button
          type="submit"
          form="ag-wz-you"
          className="ag-tour-cta"
          disabled={busy || badBirth || !youToSave}
        >
          {t("tour.wz_next")}
        </button>
      </>
    );
  } else if (at === "residence") {
    body = (
      <div className="ag-wz-grid">
        {(places?.jurisdictions ?? []).map((j) => (
          <Card
            key={j.code}
            on={home === j.code}
            onPick={() => {
              setHome(j.code);
              answered(j.code.toLowerCase());
              settings.save("tax_residence", j.code);
              next();
            }}
            title={t(j.label_key)}
            mark={j.flag}
          />
        ))}
      </div>
    );
    foot = skip;
  } else if (at === "source") {
    body = (
      <div className="ag-wz-grid">
        {SOURCES.map((id) => (
          <Card
            key={id}
            on={source === id}
            onPick={() => {
              setSource(id);
              answered(id);
              next();
            }}
            title={t(`tour.wz_source_${id}`)}
          />
        ))}
      </div>
    );
    foot = skip;
  } else if (at === "ai") {
    body = (
      <div className="ag-wz-grid">
        <Card
          on={uses === true}
          onPick={() => {
            setUses(true);
            answered("yes");
            move("which");
          }}
          title={t("tour.wz_yes")}
          line={t("tour.wz_ai_yes_line")}
        />
        <Card
          on={uses === false}
          onPick={() => {
            setUses(false);
            answered("no");
            toProfile();
          }}
          title={t("tour.wz_no")}
          line={t("tour.wz_ai_no_line")}
        />
      </div>
    );
    foot = skipAi;
  } else if (at === "which") {
    body = (
      <div className="ag-wz-grid">
        {AIS.map((id) => (
          <Card
            key={id}
            on={which === id}
            onPick={() => {
              setWhich(id);
              answered(id);
              setAt("memo");
            }}
            title={t(`tour.wz_ai_${id}`)}
            mark={<AiLogo id={id} />}
          />
        ))}
      </div>
    );
    foot = skipAi;
  } else if (at === "connect") {
    body = (
      <section className="ag-welcome-ai">
        <p className="ag-welcome-line">{t("tour.wz_connect_copy")}</p>
        <CopyLine
          text={connector?.url ?? ""}
          label={t("tour.wz_copy_url")}
          onCopied={() => setUrlCopied(true)}
        />
        <ol className="ag-wz-steps">
          {[1, 2, 3].map((n) => (
            <li key={n}>
              {t(`tour.wz_connect_${which}_${n}`)}
              {n === 1 && CONNECTORS_AT[which] && (
                <>
                  {" "}
                  <a
                    href={CONNECTORS_AT[which]}
                    target="_blank"
                    rel="noopener noreferrer"
                  >
                    {t("tour.wz_connect_open")}
                  </a>
                </>
              )}
            </li>
          ))}
        </ol>
        {which === "claude" && (
          <p className="ag-welcome-hint ag-wz-alt">
            {t("tour.wz_connect_claude_team")}
          </p>
        )}

        <p className={connected ? "ag-welcome-ok" : "ag-welcome-cap"} role="status">
          {connected ? t("tour.wz_connect_ok") : t("tour.wz_connect_wait")}
        </p>
        {!connected && (
          <ConnectorOutcome
            app={which === "chatgpt" ? "chatgpt" : "claude"}
            src="tour"
            copied={urlCopied}
          />
        )}
      </section>
    );
    foot = (
      <>
        {connected ? (
          cta(t("tour.wz_next"), () => {
            answered("connected");
            next();
          })
        ) : (
          <button
            type="button"
            className="ag-tour-quiet"
            onClick={() => {
              skipped();
              next();
            }}
          >
            {t("tour.wz_connect_skip")}
          </button>
        )}
      </>
    );
  } else if (at === "memo") {
    body = (
      <section className="ag-welcome-ai">
        <p className="ag-welcome-line">{t("tour.wz_memo_ask", { ai })}</p>
        <CopyLine
          text={t("tour.wz_memo_prompt")}
          label={t("tour.wz_copy_prompt")}
          wrap
        />
        <textarea
          className="ag-wz-text"
          rows={6}
          maxLength={20000}
          value={memo}
          placeholder={t("tour.wz_memo_ph")}
          aria-label={t("tour.wz_memo_h", { ai })}
          onChange={(event) => setMemo(event.target.value)}
        />
        <small className="ag-welcome-cap">{t("tour.wz_memo_note")}</small>
        {err}
      </section>
    );
    foot = (
      <>
        {skipMemo}
        {cta(t("tour.wz_review"), review, !memo.trim())}
      </>
    );
  } else if (at === "review") {
    body = (
      <>
        <ul className="ag-wz-mem">
          {shown.map((s, k) => {
            const on = !off.includes(k);
            return (
              <li key={s.text}>
                <button
                  type="button"
                  className={on ? "ag-wz-mrow ag-wz-on" : "ag-wz-mrow"}
                  aria-pressed={on}
                  onClick={() => setOff(on ? [...off, k] : off.filter((x) => x !== k))}
                >
                  <span className="ag-wz-mck" aria-hidden="true">
                    {on ? "✓" : ""}
                  </span>
                  <span>{s.text}</span>
                </button>
              </li>
            );
          })}
        </ul>
        <small className="ag-welcome-cap">
          {t("tour.wz_review_n", { kept: kept.length, total: shown.length })}
          {found && found.over > 0
            ? ` · ${t("tour.wz_review_over", { n: found.over })}`
            : ""}
        </small>
        {err}
      </>
    );
    foot = (
      <>
        {skipMemo}
        {cta(t("tour.wz_review_save", { n: kept.length }), keep, !kept.length)}
      </>
    );
  } else if (at === "risk" || at === "horizon" || at === "knowledge") {
    const list = options?.[at] ?? [];
    const value = at === "risk" ? risk : at === "horizon" ? horizon : knowledge;
    const pick = at === "risk" ? setRisk : at === "horizon" ? setHorizon : setKnowledge;
    body = (
      <div className="ag-wz-grid">
        {list.map((o) => (
          <Card
            key={o}
            on={value === o}
            onPick={() => {
              pick(o);
              answered(o.toLowerCase());
              next();
            }}
            title={t(optionKey(at, o))}
            line={at === "horizon" ? undefined : t(`profile.iv_${at}_${o}_line`)}
          />
        ))}
      </div>
    );
    foot = skip;
  } else if (at === "focus") {
    body = (
      <div className="ag-wz-groups">
        {groups.map(([g, list]) =>
          list.length ? (
            <section key={g} className="ag-wz-group">
              <h3 className="ag-wz-gh">{t(`profile.iv_focus_group_${g}`)}</h3>
              <div className="ag-wz-chips">
                {list.map((o) => (
                  <button
                    key={o}
                    type="button"
                    className={focus.includes(o) ? "ag-wz-chip ag-wz-on" : "ag-wz-chip"}
                    aria-pressed={focus.includes(o)}
                    onClick={() => setFocus(toggled(focus, o))}
                  >
                    {area(o)}
                  </button>
                ))}
              </div>
            </section>
          ) : null,
        )}
      </div>
    );
    foot = (
      <>
        {skip}
        {cta(t("tour.wz_next"), () => {
          if (focus.length) answered(focus.join(",").toLowerCase());
          else skipped();
          next();
        })}
      </>
    );
  } else if (at === "constraints") {
    body = (
      <div className="ag-wz-chips">
        {(options?.constraints ?? [])
          .filter((o) => !o.endsWith("_tax"))
          // Tax residence was the second question: do not ask it twice.
          .filter((o) => !(home && (o === "spain_tax" || o === "us_tax")))
          .map((o) => (
            <button
              key={o}
              type="button"
              className={constraints.includes(o) ? "ag-wz-chip ag-wz-on" : "ag-wz-chip"}
              aria-pressed={constraints.includes(o)}
              onClick={() => setConstraints(toggled(constraints, o))}
            >
              {t(optionKey("constraints", o))}
            </button>
          ))}
      </div>
    );
    foot = (
      <>
        {skip}
        {cta(t("tour.wz_next"), () => {
          if (constraints.length) answered(constraints.join(",").toLowerCase());
          else skipped();
          next();
        })}
      </>
    );
  } else if (at === "notes") {
    body = (
      <>
        <textarea
          className="ag-wz-text"
          rows={5}
          maxLength={NOTES_MAX}
          value={notes}
          placeholder={t("profile.iv_notes_ph")}
          aria-label={t("tour.wz_notes_q")}
          onChange={(event) => setNotes(event.target.value)}
        />
        {err}
      </>
    );
    foot = (
      <>
        <button
          type="button"
          className="ag-tour-quiet"
          disabled={busy}
          onClick={() => finish("")}
        >
          {t("tour.wz_skip")}
        </button>
        {cta(t("tour.wz_finish"), () => finish(notes))}
      </>
    );
  } else {
    body = null;
    foot = (
      <>
        <button
          type="button"
          className="ag-tour-quiet"
          onClick={() => {
            note("done", "finished", since.current, "tour");
            onTour();
          }}
        >
          {t("tour.wz_done_tour")}
        </button>
        {importNow ? (
          <button
            type="button"
            className="ag-tour-quiet"
            onClick={() => {
              note("done", "finished", since.current, "close");
              onClose();
            }}
          >
            {t("tour.wz_done_close")}
          </button>
        ) : null}
        {importNow
          ? cta(t("tour.wz_done_import"), () => {
              note("done", "finished", since.current, "import");
              importNow();
            })
          : cta(t("tour.wz_done_close"), () => {
              note("done", "finished", since.current, "close");
              onClose();
            })}
      </>
    );
  }

  const last = at === "done";
  // Its last screen is the import behind it.
  if (last && short) return null;
  return (
    <div ref={scrim} className="ag-tour-scrim ag-wz-screen">
      <div
        ref={card}
        tabIndex={-1}
        className="ag-tour ag-welcome ag-wz"
        role="dialog"
        aria-modal="true"
        aria-label={t("tour.wz_title")}
      >
        <header className="ag-wz-top">
          <span className="ag-tour-title">{t("tour.wz_title")}</span>
          {last ? null : (
            <button
              type="button"
              className="ag-tour-quiet ag-wz-skipall"
              disabled={busy}
              onClick={skipAll}
            >
              {t("tour.wz_skip_all")}
            </button>
          )}
        </header>
        <div className={last ? "ag-wz-main ag-wz-end" : "ag-wz-main"}>
          {last ? null : (
            <div
              className="ag-wz-bar"
              role="progressbar"
              aria-valuemin={1}
              aria-valuemax={order.length}
              aria-valuenow={index + 1}
              aria-valuetext={t("tour.wz_progress", {
                n: index + 1,
                total: order.length,
              })}
            >
              <span style={{ width: `${((index + 1) / order.length) * 100}%` }} />
            </div>
          )}
          <h2 className="ag-tour-h">{heading[at]}</h2>
          {sub[at] ? <p className="ag-tour-intro">{sub[at]}</p> : null}
          {body}
        </div>
        <footer className="ag-tour-foot">
          {index > 0 && !last ? (
            <button
              type="button"
              className="ag-tour-quiet ag-wz-back"
              disabled={busy}
              onClick={back}
            >
              {t("tour.wz_back")}
            </button>
          ) : null}
          {foot}
        </footer>
      </div>
    </div>
  );
}
