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
 *   (exit rules and buy zone).
 *
 * `router.MOVED` lands Profile's old `?tab=iv` and `?tab=plan` links on the
 * matching tab. Nothing has a Save button, as on Profile.
 */

import { useT } from "../../shell/i18n";
import { useRoute } from "../../shell/router";
import { useGuest } from "../../shell/session";
import { SignInWall } from "../../shell/guest";
import { useStuck } from "../../shell/useStuck";
import { useAssistantChanges } from "../../shell/assistant";
import { Card } from "../../ui/Settings";
import { Tabs } from "../../ui/Tabs";
import { Investor } from "./Investor";
import { Entry, Plan as Goals } from "./Goals";
import { JournalRules } from "./JournalRules";
import { MemoryCard } from "./MemoryCard";

const PLAN_TABS = [
  { id: "profile", label: "profile.plan_tab_profile" },
  { id: "goals", label: "profile.plan_tab_goals" },
  { id: "rules", label: "profile.plan_tab_rules" },
] as const;

export default function Page() {
  if (useGuest()) return <SignInWall text="common.sign_in" />;
  return <MyPlan />;
}

function MyPlan() {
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
      </header>

      {/* A tab switch is not a navigation the back button should walk through. */}
      <div ref={bar} className="pr-tabsbar" data-stuck={stuck ? "" : undefined}>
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
 */
function Rules() {
  const t = useT();
  // An assistant edit to a holding's rules re-reads the board.
  const saved = useAssistantChanges("set_criteria");
  return (
    <div className="pl-rules">
      <section className="pl-block" aria-labelledby="pl-buy">
        <div className="pl-blockhead">
          <h2 id="pl-buy">{t("profile.rules_buy")}</h2>
          <p>{t("profile.rules_buy_sub")}</p>
        </div>
        <Entry />
      </section>
      <section className="pl-block" aria-labelledby="pl-each">
        <div className="pl-blockhead">
          <h2 id="pl-each">{t("profile.rules_each")}</h2>
          <p>{t("profile.rules_each_sub")}</p>
        </div>
        <Card>
          <JournalRules saved={saved} />
        </Card>
      </section>
    </div>
  );
}
