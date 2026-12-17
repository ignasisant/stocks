/**
 * Mi plan — who the reader is as an investor and the rules they hold the book
 * to, in one place.
 *
 * It was three tabs of Profile (the investor profile, the plan, and the rules
 * by holding inside the journal), each between settings that have nothing to
 * do with investing. Together they are what the assistant reads before it
 * advises and what Review and the daily card measure a move against, so they
 * sit under Portfolio as a page of their own:
 *
 * - Tu perfil: the investor profile, and what the assistant remembers.
 * - Objetivos: the plan's numbers — mix, caps, contribution, reserve, cash.
 * - Reglas: the entry checklist for the whole book, then each holding's rules
 *   (exit rules and buy zone), with an index of the two.
 *
 * `router.MOVED` lands Profile's old `?tab=iv` and `?tab=plan` links on the
 * matching tab. Nothing has a Save button, as on Profile.
 */

import { useState } from "react";
import type { Coverage } from "../../api.gen";
import { get } from "../../shell/api";
import { useT } from "../../shell/i18n";
import { useRoute } from "../../shell/router";
import { useStuck } from "../../shell/useStuck";
import { useAssistantChanges } from "../../shell/assistant";
import { useApi } from "../../shell/useApi";
import { Card } from "../../ui/Settings";
import { WalkButton } from "../../shell/PageTour";
import { Tabs } from "../../ui/Tabs";
import { Investor } from "./Investor";
import { Entry, EntryAsk, Plan as Goals, Section, useActive } from "./Goals";
import { eachStands, JournalRules } from "./JournalRules";
import { MemoryCard } from "./MemoryCard";

const PLAN_TABS = [
  { id: "profile", label: "profile.plan_tab_profile" },
  { id: "goals", label: "profile.plan_tab_goals" },
  { id: "rules", label: "profile.plan_tab_rules" },
] as const;

export default function MyPlan() {
  const t = useT();
  const { params, setParams } = useRoute();
  const asked = params.get("tab") ?? "";
  const tab = PLAN_TABS.some((entry) => entry.id === asked) ? asked : "profile";
  const [bar, stuck] = useStuck<HTMLDivElement>();

  return (
    <>
      <header className="pr-head">
        <h1 className="pr-title">{t("nav.plan")}</h1>
        <span className="pr-savehint">{t("profile.saves_instantly")}</span>
        <WalkButton page="plan" />
      </header>

      {/* A tab switch is not a navigation the back button should walk through. */}
      <div
        ref={bar}
        className="pr-tabsbar"
        data-walk="plan-tabs"
        data-stuck={stuck ? "" : undefined}
      >
        <Tabs
          className="pr-tabs"
          label={t("nav.plan")}
          items={PLAN_TABS.map((entry) => ({ id: entry.id, label: t(entry.label) }))}
          active={tab}
          onPick={(id) => setParams({ tab: id })}
        />
      </div>

      {tab === "profile" && <Investor rail={<MemoryCard />} />}
      {tab === "goals" && <Goals />}
      {tab === "rules" && <Rules />}
    </>
  );
}

/**
 * Two blocks, by reach: the checklist every buy or add in the book is held to,
 * then each holding's own rules. The second holds the buy zone as well as the
 * exits, so it is named for its reach rather than for selling.
 *
 * Beside them, the index Objetivos has: both blocks and where each stands,
 * pressed to land on it. On a narrow page it leads, so the rules by holding
 * are named on the first screen even when the checklist fills it — they are
 * what the daily card's "set an exit rule" and "a rule was met" land here for.
 */
const RULE_BLOCKS = ["plan-entry", "plan-each"] as const;

function Rules() {
  const t = useT();
  // An assistant edit to a holding's rules re-reads the board.
  const saved = useAssistantChanges("set_criteria");
  const coverage = useApi(() => get<Coverage>("/journal/coverage"), [saved]);
  const [lines, setLines] = useState<number | null>(null);
  const active = useActive(RULE_BLOCKS);
  return (
    <div className="pr-body">
      <div className="pr-main pl-rules">
        <section
          id="plan-entry"
          tabIndex={-1}
          className="pl-block"
          aria-labelledby="pl-buy"
        >
          <div className="pl-blockhead">
            <div>
              <h2 id="pl-buy">{t("profile.rules_buy")}</h2>
              <p>{t("profile.rules_buy_sub")}</p>
            </div>
            <EntryAsk />
          </div>
          <Entry onLines={setLines} />
        </section>
        <section
          id="plan-each"
          tabIndex={-1}
          className="pl-block"
          aria-labelledby="pl-each"
        >
          <div className="pl-blockhead">
            <div>
              <h2 id="pl-each">{t("profile.rules_each")}</h2>
              <p>{t("profile.rules_each_sub")}</p>
            </div>
          </div>
          <Card>
            <JournalRules query={coverage} />
          </Card>
        </section>
      </div>

      <aside className="pr-rail pl-rail">
        <Card walk="rules-sum">
          <nav className="pr-sum" aria-label={t("profile.rules_idx_label")}>
            <span className="pr-sum-t">{t("profile.rules_idx_title")}</span>
            <ol className="pl-idx">
              <Section
                id="plan-entry"
                active={active}
                label={t("profile.rules_buy")}
                value={
                  lines === null
                    ? "—"
                    : lines === 0
                      ? t("profile.iv_sum_none")
                      : t(lines === 1 ? "profile.entry_idx_one" : "profile.entry_idx", {
                          n: lines,
                        })
                }
              />
              <Section
                id="plan-each"
                active={active}
                label={t("profile.rules_each")}
                {...eachStands(t, coverage)}
              />
            </ol>
          </nav>
        </Card>
      </aside>
    </div>
  );
}
