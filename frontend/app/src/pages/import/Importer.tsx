/**
 * The import itself, a step per screen, whoever is asking for it.
 *
 * Two doors open on it. The Import page (`Import.tsx`) has the book beside it:
 * what it holds, the repairs it waits on, the last batch and its undo. The gate
 * (`Gate.tsx`) is the whole app of an account with no book yet, and offers the
 * ways in that are not a file. Past the door it is one flow: read the file, ask
 * what only the reader can say, show them their companies, save.
 *
 * Nothing here reports a count where it could report the rows, and the commit's
 * own answer is what is shown afterwards, not the preview's prediction of it.
 */

import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, DragEvent, FocusEvent, ReactNode } from "react";
import { Loaded, Refreshable, Skeleton } from "../../shell/Layout";
import { dropDraft } from "../../shell/draft";
import { useT } from "../../shell/i18n";
import { reportProblem } from "../../shell/report";
import { useRoute } from "../../shell/router";
import { useSession } from "../../shell/session";
import { useApi } from "../../shell/useApi";
import {
  MAX_BYTES,
  asBase64,
  book,
  heldTickers,
  lastImport,
  nameOf,
  note,
  preview as previewOf,
  reportUnreadable,
  scanMoves,
} from "./api";
import type { Meaning, Platform, Preview, Result, Row, Staged } from "./api";
import { Bring, Later } from "./Bring";
import { jump } from "./Card";
import { Printed } from "./Company";
import { CommitPanel } from "./Commit";
import { Committed } from "./Done";
import type { Booked } from "./Done";
import { Glyph } from "./Glyph";
import { Holdings } from "./Holdings";
import {
  forget,
  keep,
  land,
  mark,
  preview as remembered,
  reanswered,
  restored,
} from "./kept";
import { LastBatch } from "./Last";
import { Ledger } from "./Ledger";
import { Manual } from "./Manual";
import { pastedFile } from "./paste";
import { ReadAs } from "./ReadAs";
import { Reading } from "./Reading";
import { Repairs } from "./RepairCard";
import { Review } from "./Review";
import { Rich } from "./Rich";
import { Sample } from "./Sample";
import { PASTE_DRAFT, Source } from "./Source";
import { Step } from "./Step";
import { STUCK_AFTER, missed } from "./stuck";
import { heldSet, kindsOf, moneyOf, newPositions, writtenRows } from "./tally";
import { platformHint, useVocabulary } from "./text";
import { ToAssistant } from "./ToAssistant";
import { Trading212 } from "./Trading212";
import { NO_WIPE, Wipe } from "./Wipe";
import type { WipeChoice } from "./Wipe";
import "./import.css";
import "./steps.css";

/** What the gate does with the reader's two ways out of it. */
export type GateWays = {
  /** The lot is in: open the whole app. */
  onOpen: () => void;
  /** A step is under way: the gate must outlast the commit in it. */
  onStep: (on: boolean) => void;
  /** In without a book: "I don't invest yet" ("lite") or "let me look around
   *  first" ("look"). Rejects when it could not be stored. Absent where the
   *  reader already took one of them and came back for the import. */
  onNotYet?: (why: "lite" | "look") => Promise<void>;
};

export function Importer({
  platforms,
  accepts,
  canMail = false,
  gate,
}: {
  platforms: Platform[];
  /** Every extension the server reads, whichever platform is picked. */
  accepts: string[];
  /** The link to this page can be mailed to the reader. */
  canMail?: boolean;
  /** This is the first screen of an account with no book, not a page. */
  gate?: GateWays;
}) {
  const t = useT();
  const vocab = useVocabulary();
  const { params, setParams } = useRoute();
  const { reload } = useSession();
  // Where the reader is while no file is being read.
  const [on, setOn] = useState<"pick" | "later" | "type">("pick");
  // Nothing takes the focus on arrival: only a step the reader moved to does.
  const [moved, setMoved] = useState(false);
  const go = (to: "pick" | "later" | "type") => {
    setMoved(true);
    setOn(to);
    if (to === "type") note("type_open");
  };
  // What the page held when the reader followed one of its links away: back
  // here, the review they left rather than an empty drop zone (`kept`).
  const [left] = useState(restored);
  // Bumped by anything that writes: the ledger count, the last-import record,
  // both repairs and the preview itself are stale the moment a commit, an
  // undo, a repair or a wipe lands.
  const [writes, setWrites] = useState(0);
  const wrote = () => {
    forget();
    setWrites((n) => n + 1);
  };
  // A write re-reads both; the figures on screen stay up, dimmed, meanwhile.
  const ledger = useApi(() => book(), [writes], { keep: true });
  const last = useApi(() => lastImport(), [writes], { keep: true });
  const record = last.state === "loaded" ? last.data : null;
  // No platform named by the link or the page left behind: the one the last
  // import used, which is the likeliest for the next. Still a plain choice.
  // The reader no longer picks a broker up front: the file says whose it is.
  // A platform only enters when they correct the reading ("¿No es? Cambiar",
  // `?platform=`), and then it is the parser tried first.
  const asked = params.get("platform") ?? left?.platform;
  const override = platforms.find((entry) => entry.key === asked) ?? null;
  const platformKey = override?.key ?? "";
  const recalled = platforms.find((e) => e.key === record?.platform);
  // Display only (the sample, the error hint): never the preview's identity.
  const platform = override ?? recalled ?? platforms[0]!;
  // The picked platform is only tried first: the model reads every file and
  // every parser checks it, so a Revolut PDF dropped under Trading 212 is read
  // anyway. An older server sends no list, and there the platform's is it.
  const kinds = accepts.length > 0 ? accepts : platform.file_types;

  const [staged, setStaged] = useState<Staged | null>(left?.staged ?? null);
  const [oversize, setOversize] = useState<number | null>(null);
  // A pasted or dropped format nothing here reads, by its extension.
  const [wrongType, setWrongType] = useState<string | null>(null);
  // A file the browser was handed and could not read.
  const [unreadable, setUnreadable] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  // What the commit booked, by kind, counted when it landed: the book moves
  // under it a moment later.
  const [booked, setBooked] = useState<Booked | null>(null);
  const [dragging, setDragging] = useState(false);
  const [wipe, setWipe] = useState<WipeChoice>(left?.wipe ?? NO_WIPE);
  // Not as the last statement with these columns was read: as a new one.
  const [fresh, setFresh] = useState(left?.answer?.fresh ?? false);
  // The preview the reader's answers gave, in place of the one they answered.
  const [told, setTold] = useState<{ of: Preview; now: Preview } | null>(null);
  // A move proposal the server no longer makes (409): ask again.
  const [again, setAgain] = useState(0);
  // Commits made here, and the splits the scan after each one found missing.
  const [commits, setCommits] = useState(0);
  const [gaps, setGaps] = useState(0);
  // Tries since the last commit that left nothing to commit (`stuck.ts`).
  const [misses, setMisses] = useState(0);
  const miss = () => setMisses((n) => n + 1);

  const [connecting, setConnecting] = useState(false);

  const file = useRef<HTMLInputElement>(null);
  const pasted = useRef("");
  const root = useRef<HTMLDivElement>(null);

  // Before the preview is asked, so the ask finds this statement kept.
  useEffect(() => keep(staged, wipe, platformKey), [staged, wipe, platformKey]);

  // The platform is part of this query's identity and not just its input: it
  // is the parser tried first, and the one whose reading the model is checked
  // against. The wipe is too: with it set, validation runs against an empty ledger, and a
  // preview taken without it is a preview of a different import. And so is
  // every write — the rail can undo a batch or book a transfer while a preview
  // is on screen, and the preview is validated against the ledger it moved.
  const preview = useApi(
    async () =>
      staged
        ? await remembered(
            platformKey,
            staged,
            wipe.on,
            () => previewOf(platformKey, staged, wipe.on, fresh ? { fresh } : {}),
            fresh,
          )
        : null,
    [platformKey, staged, wipe.on, writes, fresh],
  );
  useEffect(() => {
    if (preview.state === "loaded") land(root.current);
  }, [preview.state]);
  // One reading, one count: a rail write validates the same statement again
  // and is not another try, the same file under another platform is.
  const tried = useRef<{ platform: string; staged: Staged | null; data: unknown }>({
    platform: "",
    staged: null,
    data: null,
  });
  const outcome = preview.state === "loaded" ? preview.data : null;
  useEffect(() => {
    const seen = tried.current;
    if (!staged || outcome === null || outcome === seen.data) return;
    const same = seen.platform === platformKey && seen.staged === staged;
    tried.current = { platform: platformKey, staged, data: outcome };
    if (!same && missed(outcome)) miss();
    // `staged` and the platform are read, not watched: a change to either
    // without a new outcome stops at the `seen.data` check above.
  }, [outcome, staged, platformKey]);

  const held = ledger.state === "loaded" ? ledger.data : null;
  // What the repairs work on and what the example statement must not be offered
  // against. Demo rows are neither: they are deleted by the first real import,
  // and `_real_rows` leaves them out of both scans for the same reason.
  const real = held ? (held.complete ? held.total - held.demo : held.total) : 0;
  const nothingReal = held !== null && held.complete && real === 0;
  const hasLast = !!record?.filename;
  const empty = !staged && !result && nothingReal && record !== null && !hasLast;

  // Asked here rather than inside the rail card, because the phone banner at
  // the top of the task needs the same count.
  const moveScan = useApi(
    async () => (real > 0 ? await scanMoves() : { moves: [] }),
    [real > 0, writes, again],
  );
  const moves = moveScan.state === "loaded" ? moveScan.data.moves : [];
  // What the book holds now, to tell a purchase of a name already held from a
  // first one. Ledger only, so it never waits on a price.
  const heldNow = useApi(
    async () => (real > 0 ? heldSet(await heldTickers()) : new Set<string>()),
    [real > 0, writes],
    { keep: true },
  );
  const heldTickerSet = heldNow.state === "loaded" ? heldNow.data : null;

  const stage = async (
    name: string,
    blob: Blob,
    surface: "import" | "paste" = "import",
    example = false,
  ) => {
    setResult(null);
    if (blob.size > MAX_BYTES) {
      // Said before the upload rather than after: the API answers 413 above
      // this, and a reader who waited for the round trip learns nothing extra.
      setUnreadable(false);
      setOversize(blob.size);
      setStaged(null);
      miss();
      return;
    }
    setOversize(null);
    setUnreadable(false);
    setFresh(false);
    let content: string;
    try {
      content = await asBase64(blob);
    } catch (error) {
      // A phone can hand over a file it cannot open — one still in Drive, one
      // shared out of a chat app — and the read fails before anything is sent.
      // Said here, and reported, because otherwise nobody hears of it: not the
      // reader, who saw the zone do nothing, nor the server.
      setUnreadable(true);
      setStaged(null);
      // So picking the same file again, once it is saved locally, still fires.
      if (file.current) file.current.value = "";
      reportUnreadable(platformKey, name, blob, error);
      miss();
      return;
    }
    setStaged({ filename: name, content, bytes: blob.size, surface, example });
  };

  const onPick = (event: ChangeEvent<HTMLInputElement>) => {
    const picked = event.target.files?.[0];
    if (picked) {
      setWrongType(null);
      void stage(nameOf(picked, kinds), picked);
    }
  };

  // A dropped file skips the dialog, and with it the `accept` filter the
  // dialog applies — so the extension is checked here, and a format nothing
  // here reads is named the way a pasted one is.
  const onDrop = (event: DragEvent<HTMLLabelElement>) => {
    event.preventDefault();
    setDragging(false);
    const dropped = event.dataTransfer.files[0];
    if (!dropped) return;
    const kind = dropped.name.includes(".")
      ? (dropped.name.split(".").pop() ?? "").toLowerCase()
      : "";
    if (!kinds.includes(kind)) {
      setWrongType(kind || "?");
      setStaged(null);
      miss();
      return;
    }
    setWrongType(null);
    void stage(dropped.name, dropped);
  };

  const onPaste = (event: FocusEvent<HTMLTextAreaElement>) => {
    const text = event.target.value.trim();
    if (!text || text === pasted.current) return;
    pasted.current = text;
    // Read in: it is staged now, so a reload must not bring it back to stage again.
    dropDraft(PASTE_DRAFT);
    const asFile = pastedFile(text, kinds);
    if ("wrong" in asFile) {
      // A base64 format nothing here reads: named here, where it can be said
      // in one sentence, rather than deep inside a reader that would report it
      // as an unreadable file.
      setWrongType(asFile.wrong);
      setStaged(null);
      miss();
      return;
    }
    setWrongType(null);
    void stage(asFile.filename, asFile.blob, "paste");
  };

  const clear = () => {
    setStaged(null);
    setOversize(null);
    setWrongType(null);
    setUnreadable(false);
    setResult(null);
    setWipe(NO_WIPE);
    pasted.current = "";
    if (file.current) file.current.value = "";
  };

  // The staged statement stays: the platform is only the parser tried first,
  // and the preview, keyed on it, reads the same file again under the new one.
  const choose = (key: string) => {
    if (key === platformKey) return;
    // "" is kept in the link on purpose: it says "no override" and stops
    // the page left behind (`left`) speaking for the reader again.
    setParams({ platform: key });
    setResult(null);
  };

  // Everything that stopped the statement being read, as the zone's own
  // lines: what went wrong, and what to do about it.
  const types = kinds.map((kind) => kind.toUpperCase()).join(", ");
  const errors: string[] = [];
  if (oversize !== null)
    errors.push(
      t("import.file_too_large", {
        size: (oversize / (1024 * 1024)).toFixed(1),
        cap: MAX_BYTES / (1024 * 1024),
      }),
    );
  if (wrongType !== null)
    errors.push(t("import.wrong_type", { kind: wrongType.toUpperCase(), types }));
  if (unreadable) errors.push(t("import.unreadable"));
  if (staged && preview.state === "loaded" && preview.data && !preview.data.ok)
    errors.push(
      override
        ? t("import.nothing_read", {
            platform: override.label,
            hint: platformHint(t, override),
          })
        : t("import.nothing_read_any"),
    );
  const stuck = misses >= STUCK_AFTER && !result;
  // A statement nothing could read goes back to where a file is chosen, with
  // the reason beside the button that takes another.
  const reviewing =
    staged !== null &&
    !(preview.state === "loaded" && preview.data !== null && !preview.data.ok);

  const done = (committed: Result, sent: Row[], base: string | null) => {
    setMoved(true);
    setResult(committed);
    setBooked({
      kinds: kindsOf(sent, committed.rejected),
      fresh: heldTickerSet ? newPositions(sent, heldTickerSet).length : null,
      // What was written, not what was previewed: a row the commit refused is
      // in neither side of any figure.
      money: base ? moneyOf(writtenRows(sent, committed.rejected)) : null,
      base,
    });
    setOn("pick");
    setStaged(null);
    setWipe(NO_WIPE);
    pasted.current = "";
    if (file.current) file.current.value = "";
    setMisses(0);
    if (committed.imported > 0) {
      setCommits((n) => n + 1);
      // A first book changes what the shell draws. The gate stays until the
      // reader has read that it is saved, and opens the app itself.
      if (!gate) reload();
    }
    wrote();
  };
  const discard = () => {
    setMoved(true);
    // The next file is read as itself, not as the last one was corrected to.
    if (platformKey) setParams({ platform: undefined });
    clear();
  };

  const taking = {
    accepts: kinds,
    dragging,
    file,
    onDragging: setDragging,
    onDrop,
    onPick,
  };
  const connect = (
    <Trading212
      onReady={(name, blob) => {
        setWrongType(null);
        void stage(name, blob);
      }}
      onToggle={() => setConnecting((open) => !open)}
      open={connecting}
    />
  );

  /** The statement as it was read: dated first where it carries no dates. */
  function read(first: Preview): ReactNode {
    if (!staged) return null;
    const shown = told?.of === first ? told.now : first;
    const reread = async (said: Record<string, Meaning>, recipe: Preview["recipe"]) => {
      const outcome = await previewOf(platformKey, staged, wipe.on, {
        said,
        recipe,
        fresh,
      });
      if (outcome.ok) {
        reanswered(outcome);
        setTold({ of: first, now: outcome.value });
      }
      return outcome;
    };
    const readAs = (
      <ReadAs
        onChange={choose}
        onFresh={() => setFresh(true)}
        onReplace={discard}
        override={platformKey}
        platforms={platforms}
        preview={shown}
      />
    );
    if (shown.kind === "positions" && (shown.holdings ?? []).length > 0)
      return (
        <Step
          key={shown.digest}
          lede={t("import.rv_dates_lede")}
          onDiscard={discard}
          title={t("import.rv_dates_q")}
        >
          {readAs}
          <Holdings preview={shown}>
            {(dated) => (
              <CommitPanel
                before={held ? real : null}
                held={heldTickerSet}
                keep={false}
                onCommitted={(committed, sent) =>
                  done(committed, sent, dated.base ?? null)
                }
                platforms={platforms}
                preview={dated}
                staged={staged}
                wipe={wipe}
              />
            )}
          </Holdings>
          {wiping}
        </Step>
      );
    const reading = `${shown.digest}:${shown.platform}:${wipe.on}`;
    return (
      <Printed value={shown.names ?? {}}>
        <Review
          extra={wiping}
          held={heldTickerSet}
          key={reading}
          onCommitted={(committed, sent, batch) =>
            done(committed, sent, batch.base ?? null)
          }
          onDiscard={discard}
          platforms={platforms}
          preview={shown}
          readAs={readAs}
          reading={reading}
          reread={reread}
          staged={staged}
          wipe={wipe}
        />
      </Printed>
    );
  }

  const wiping = gate ? null : (
    <Wipe hasLast={hasLast} onChange={setWipe} total={held?.total ?? 0} value={wipe} />
  );

  let step: ReactNode = null;
  if (reviewing)
    step =
      preview.state === "loaded" && preview.data?.ok ? (
        read(preview.data.value)
      ) : (
        <Step key="reading" onDiscard={discard} title={t("import.rv_reading")}>
          <Loaded query={preview} skeleton={<Reading />}>
            {() => null}
          </Loaded>
        </Step>
      );
  else if (result)
    step = (
      <Committed
        booked={booked}
        gaps={gate ? 0 : gaps}
        ledger={ledger}
        onAgain={gate ? undefined : clear}
        onOpen={gate && result.imported > 0 ? gate.onOpen : gate ? clear : undefined}
        onUndone={() => {
          setResult(null);
          wrote();
        }}
        result={result}
      />
    );
  else if (on === "type")
    step = (
      <Manual
        onBack={() => go("pick")}
        onCommitted={(committed, sent) => done(committed, sent, null)}
      />
    );
  else if (gate && on === "later")
    step = (
      <Later canMail={canMail} onBack={() => go("pick")} onType={() => go("type")} />
    );
  else if (gate)
    step = (
      <Bring
        {...taking}
        canMail={canMail}
        connect={connect}
        errors={errors}
        onLater={() => {
          note("guide", "later");
          go("later");
        }}
        onNotYet={gate.onNotYet}
        onPaste={onPaste}
        onType={() => go("type")}
        platforms={platforms}
        quiet={!moved}
      />
    );

  // Who reached this screen, against who got past it.
  // Only the first screen of a new account counts as "the gate was shown".
  const gated = gate?.onNotYet !== undefined;
  useEffect(() => {
    if (gated) note("gate");
  }, [gated]);

  const onStep = gate?.onStep;
  const stepping = reviewing || result !== null || on === "type";
  useEffect(() => {
    onStep?.(stepping);
    return () => onStep?.(false);
  }, [onStep, stepping]);

  // One step at a time has the screen: the book beside it comes back with the
  // answer, where its repairs are about what was just written.
  const solo = gate !== undefined || reviewing || (on === "type" && !result);
  return (
    <div
      className={solo ? "im-body im-body-solo" : "im-body"}
      onClickCapture={(event) => mark(root.current, event.nativeEvent)}
      ref={root}
    >
      <div className="im-main">
        {step ?? (
          <>
            <Head quiet={!moved} />

            {/* Beside the task the repairs card says this itself; under it, the
                card is a screen away, so the one line that matters comes up here. */}
            {moves.length > 0 && (
              <button
                className="im-banner"
                onClick={() => jump("im-repairs")}
                type="button"
              >
                <Glyph name="info" />
                <span>{vocab.tn("import.repairs_banner", moves.length)}</span>
                <Glyph name="right" />
              </button>
            )}

            <Source
              {...taking}
              assistant={<ToAssistant accepts={kinds} onHanded={clear} staged={null} />}
              connect={connect}
              errors={errors}
              onPaste={onPaste}
              platforms={platforms}
              // Before the preview and not beside the commit: the wipe decides
              // what the validation is run against.
              wipe={wiping}
            />
          </>
        )}

        {/* Three tries and nothing booked: the fourth is not going to differ,
            so the page says so and offers the two ways that do not need the
            file to be read. Nothing is sent unless the reader writes it. */}
        {stuck && !reviewing && on === "pick" && (
          <section
            aria-labelledby="im-stuck-title"
            aria-live="polite"
            className="im-card im-empty"
          >
            <h2 className="im-h3" id="im-stuck-title">
              {t("import.stuck_title")}
            </h2>
            <p className="im-fine">{t("import.stuck_caption")}</p>
            <div className="im-done-actions">
              <button
                className="im-btn im-btn-primary"
                onClick={() => go("type")}
                type="button"
              >
                {t("import.rv_type_row")}
              </button>
              <button
                className="im-btn im-btn-outline"
                onClick={() => reportProblem("bug")}
                type="button"
              >
                {t("import.stuck_report")}
              </button>
            </div>
          </section>
        )}

        {/* Only on the empty path, and only with nothing real to lose: the
            example commits somebody else's trades, which is a tour in an
            empty book and a trap in a real one. */}
        {!step && empty && (
          <Sample
            onPicked={(name, blob) => void stage(name, blob, "import", true)}
            platform={platform}
          />
        )}

        {/* No statement to hand: two or three positions typed. Shown while the
            book holds nothing real (empty or demo), never mid-review. */}
        {!step && nothingReal && !stuck && (
          <section aria-label={t("import.rv_type_title")} className="im-card im-empty">
            <p className="im-fine">{t("import.rv_type_lede")}</p>
            <button
              className="im-btn im-btn-outline"
              onClick={() => go("type")}
              type="button"
            >
              {t("import.rv_type_row")}
            </button>
          </section>
        )}

        {/* A book with trades in it is told where the form for a single one is:
            nobody looks for it on a company's page. */}
        {!step && !staged && !result && !stuck && real > 0 && (
          <section
            aria-label={t("import.type_more_title")}
            className="im-card im-empty"
          >
            <p className="im-fine">
              <Rich text={t("import.type_more")} />
            </p>
          </section>
        )}
      </div>

      {!solo && (
        <aside aria-label={t("import.book_now")} className="im-rail">
          <Ledger
            book={ledger}
            hasLast={hasLast}
            nonce={writes}
            onWiped={() => {
              // The book it was going to be validated against is gone, so the
              // preview on screen is about a ledger that no longer exists.
              clear();
              wrote();
            }}
          />
          {real > 0 && (
            <Repairs
              commits={commits}
              moves={moves}
              nonce={writes}
              onApplied={wrote}
              onGaps={setGaps}
              onStale={() => setAgain((count) => count + 1)}
            />
          )}
          <Loaded query={last} skeleton={<Skeleton rows={2} />}>
            {(batch) =>
              batch.filename ? (
                <Refreshable>
                  <LastBatch
                    onDone={() => {
                      setResult(null);
                      wrote();
                    }}
                    platforms={platforms}
                    record={batch}
                  />
                </Refreshable>
              ) : null
            }
          </Loaded>
        </aside>
      )}
    </div>
  );
}

/** The title and the one promise the page makes. */
export function Head({ quiet = true }: { quiet?: boolean }) {
  const t = useT();
  const heading = useRef<HTMLHeadingElement>(null);
  const still = useRef(quiet);
  useEffect(() => {
    if (still.current) return;
    window.scrollTo(0, 0);
    heading.current?.focus({ preventScroll: true });
  }, []);
  return (
    <header className="im-head">
      <h1 className="im-h1" ref={heading} tabIndex={-1}>
        {t("import.title")}
      </h1>
      <p className="im-lede">
        <Rich text={t("import.lede")} />
      </p>
    </header>
  );
}
