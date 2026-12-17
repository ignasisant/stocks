/**
 * Vender o reforzar → Historial: the decision journal whole, filtered in
 * place, beside the read that writes most of it. It was Perfil's «Diario»
 * tab; the rules by holding it once opened with are Mi plan's now
 * (`pages/plan/Rules`).
 *
 * One read of `GET /journal` and the filters work on what came back: the
 * journal is capped at a few hundred entries, and a filter that answers
 * between keystrokes beats one that waits on a round trip each time.
 * Proposals and rules are listed apart, and the state chips count what each
 * would show under the other filters — "Keep" included only when it is
 * shown — so a reader sees "Abierta · 3" before pressing it and gets three.
 */

import { useMemo } from "react";
import { useT } from "../../shell/i18n";
import { Loaded, Skeleton } from "../../shell/Layout";
import { Link } from "../../shell/router";
import { useAssistantChanges } from "../../shell/assistant";
import { useApi } from "../../shell/useApi";
import { among, isBoolean, isString, useKept } from "../../shell/viewMemory";
import {
  type JournalEntry,
  type JournalRecord,
  type JournalSource,
  type JournalState,
  JournalList,
  SOURCES,
  STATES,
  getJournal,
} from "../../ui/Journal";
import { Kpi, KpiGrid } from "../../ui/Kpi";
import { Card, Chips, Inline, Row, Select } from "../../ui/Settings";

type StateFilter = "all" | JournalState;
type SourceFilter = "all" | JournalSource;
type KindFilter = "proposals" | "rules";

/** The symbol without its exchange suffix, the way a reader types it. */
function bare(ticker: string): string {
  return ticker.split(".")[0]?.toLowerCase() ?? "";
}

export function Journal() {
  const t = useT();
  const saved = useAssistantChanges("set_criteria");
  const query = useApi(() => getJournal(), [saved]);
  return (
    <Card title={t("journal.log_title")} sub={t("journal.log_intro")}>
      <Loaded
        query={query}
        skeleton={
          <div className="pr-cardbody">
            <Skeleton rows={6} />
          </div>
        }
      >
        {(journal) =>
          journal.entries.length ? (
            <>
              <Record record={journal.record} />
              <Filtered entries={journal.entries} />
              {/* The same file a notes app reads whole: block ids, links
                  between entries, tags per ticker, state and source. */}
              <Row label={t("journal.export")} help={t("journal.export_help")}>
                <a className="pr-download" href="/api/v1/journal.md">
                  {t("journal.export_button")}
                </a>
              </Row>
            </>
          ) : (
            <div className="pr-cardbody">
              <p className="pr-hint">
                <Inline text={t("journal.empty")} />
              </p>
              {/* The one place proposals come from on demand: the other tab. */}
              <Link page="review" className="pr-btn ag-jr-cta">
                {t("journal.empty_cta")}
              </Link>
            </div>
          )
        }
      </Loaded>
    </Card>
  );
}

/**
 * One line on what the reader did with the advice: how many moves were
 * proposed and how many they took, turned down, let lapse or still have
 * open. Counts, not a verdict on whether taking them paid.
 */
function Record({ record }: { record: JournalRecord }) {
  const t = useT();
  if (!record.proposed) return null;
  const tiles: [string, number][] = [
    ["journal.kpi_proposed", record.proposed],
    ["journal.kpi_followed", record.followed],
    ["journal.kpi_declined", record.declined],
    ["journal.kpi_lapsed", record.lapsed],
    ["journal.kpi_open", record.open],
  ];
  return (
    <div className="pr-cardbody" data-walk="jr-record">
      <KpiGrid>
        {tiles.map(([key, n]) => (
          <Kpi key={key} label={t(key)} value={String(n)} />
        ))}
        {record.marked ? (
          <Kpi
            label={t("journal.kpi_its_way")}
            value={`${record.its_way ?? 0}/${record.marked}`}
          />
        ) : null}
      </KpiGrid>
      {/* Counts, not a verdict on whether taking them paid. */}
      <p className="pr-hint">
        <Inline text={t("journal.record_note")} />
      </p>
    </div>
  );
}

function Filtered({ entries }: { entries: JournalEntry[] }) {
  const t = useT();
  const [state, setState] = useKept<StateFilter>(
    "profile.journal.state",
    "all",
    among<StateFilter>(["all", ...STATES]),
  );
  const [source, setSource] = useKept<SourceFilter>(
    "profile.journal.source",
    "all",
    among<SourceFilter>(["all", ...SOURCES]),
  );
  const [ticker, setTicker] = useKept("profile.journal.ticker", "", isString);
  // "Keep the book as it is" asks for nothing, so it is out of the list until
  // asked for; its count stays on the toggle.
  const [quiet, setQuiet] = useKept("profile.journal.quiet", false, isBoolean);

  const filtered = useMemo(() => {
    const wanted = bare(ticker.trim());
    return entries.filter(
      (entry) =>
        (source === "all" || entry.source === source) &&
        (!wanted || bare(entry.ticker).startsWith(wanted)),
    );
  }, [entries, source, ticker]);
  const stays = filtered.filter((entry) => entry.action === "stay").length;
  const listed = quiet ? filtered : filtered.filter((entry) => entry.action !== "stay");
  // The reader's own rules sit apart from the proposals the app made, and
  // each list counts its own states.
  const ruleCount = listed.filter((entry) => entry.type === "criterion").length;
  const [kind, setKind] = useKept<KindFilter>(
    "profile.journal.kind",
    "proposals",
    among<KindFilter>(["proposals", "rules"]),
  );
  const scope = listed.filter(
    (entry) => (entry.type === "criterion") === (kind === "rules"),
  );

  const counts = useMemo(() => {
    const out: Record<string, number> = {};
    for (const entry of scope) out[entry.state] = (out[entry.state] ?? 0) + 1;
    return out;
  }, [scope]);

  const shown =
    state === "all" ? scope : scope.filter((entry) => entry.state === state);
  // A state no entry of this kind can be in is not offered.
  const stateOptions: StateFilter[] = [
    "all",
    ...STATES.filter((option) => counts[option] || option === state),
  ];
  const sourceOptions: SourceFilter[] = ["all", ...SOURCES];

  return (
    <>
      {/* On a phone the four rows close up into three lines without their
          labels: the chips, the menu and the search box name themselves. */}
      <div className="ag-jr-filters" data-walk="jr-filters">
        <Row label={t("journal.filter_kind")}>
          <Chips
            value={kind}
            options={["proposals", "rules"] as KindFilter[]}
            labelOf={(option) =>
              option === "rules"
                ? t("journal.rules_head", { n: ruleCount })
                : t("journal.proposals_head", { n: listed.length - ruleCount })
            }
            onPick={(option) => {
              setKind(option);
              setState("all");
            }}
          />
        </Row>
        <Row label={t("journal.filter_state")}>
          <Chips
            value={state}
            options={stateOptions}
            labelOf={(option) =>
              option === "all"
                ? `${t("journal.all_states")} · ${scope.length}`
                : `${t(`journal.state_${option}`)} · ${counts[option] ?? 0}`
            }
            onPick={setState}
          />
        </Row>
        <div className="ag-jr-pair">
          <Row label={t("journal.filter_source")}>
            <Select
              value={source}
              options={sourceOptions}
              labelOf={(option) =>
                option === "all"
                  ? t("journal.all_sources")
                  : t(`journal.source_${option}`)
              }
              onPick={setSource}
              label={t("journal.filter_source")}
            />
          </Row>
          <Row label={t("journal.filter_ticker")}>
            <input
              className="pr-input pr-input-sm"
              type="search"
              value={ticker}
              placeholder={t("journal.filter_ticker_hint")}
              aria-label={t("journal.filter_ticker")}
              autoCapitalize="characters"
              autoComplete="off"
              autoCorrect="off"
              enterKeyHint="search"
              spellCheck={false}
              onChange={(event) => setTicker(event.target.value)}
            />
          </Row>
        </div>
      </div>
      <div className="pr-cardbody">
        <div className="ag-jr-count">
          <p className="pr-hint" aria-live="polite">
            {shown.length
              ? t("journal.count", { n: shown.length })
              : t("journal.empty_filtered")}
          </p>
          {stays > 0 && kind === "proposals" && (
            <label className="pr-check">
              <input
                type="checkbox"
                checked={quiet}
                onChange={(event) => setQuiet(event.target.checked)}
              />
              {t("journal.show_stay", { n: stays })}
            </label>
          )}
        </div>
        {shown.length ? null : (
          <button
            type="button"
            className="pr-btn ag-jr-cta"
            onClick={() => {
              setState("all");
              setSource("all");
              setTicker("");
            }}
          >
            {t("journal.clear_filters")}
          </button>
        )}
        {shown.length ? <JournalList entries={shown} walk="jr-entry" /> : null}
      </div>
    </>
  );
}
