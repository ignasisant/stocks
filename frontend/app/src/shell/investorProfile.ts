/**
 * The investor profile's one client: its types, its limits and its one write.
 *
 * Three surfaces edit the same six fields — the first-run wizard
 * (`Welcome`), the daily nudge (`ProfilePrompt`) and the Profile page
 * (`pages/plan/Investor`). Each keeps its own layout, because each has its own
 * job, but what they send is this module's: one body, built one way, so a
 * field added or a rule changed lands on all three at once (UX-12).
 */

import type { InvestorProfile, InvestorProfileOptions, ProfileWrite } from "../api.gen";
import { get, send } from "./api";

export type { InvestorProfile, InvestorProfileOptions as ProfileOptions };

/** The six answers `PUT /profile` replaces whole. */
export type ProfileAnswers = Required<ProfileWrite>;

/** The longest note the server stores (`api/routes/prefs._MAX_NOTES`): the
 *  notes ride in every system prompt the account sends. */
export const NOTES_MAX = 2000;

/** The fields one answer at a time is picked from, as `GET /profile-options`
 *  names them and the `profile.iv_<field>_<option>` labels are keyed. */
export type ProfileField = keyof InvestorProfileOptions;

/** The i18n key of an option's label: `optionKey("risk", "low")`. */
export function optionKey(field: ProfileField, option: string): string {
  return `profile.iv_${field}_${option}`;
}

/** `list` with `option` added, or taken out if it was there. */
export function toggled(list: readonly string[], option: string): string[] {
  return list.includes(option) ? list.filter((o) => o !== option) : [...list, option];
}

/** The write body: the six answers and nothing else (not `set`, not
 *  `persona`), the notes trimmed as the server will store them. */
export function profileWrite(answers: ProfileAnswers): ProfileAnswers {
  return {
    risk: answers.risk,
    horizon: answers.horizon,
    knowledge: answers.knowledge,
    focus: answers.focus,
    constraints: answers.constraints,
    notes: answers.notes.trim(),
  };
}

export function loadProfileOptions(): Promise<InvestorProfileOptions> {
  return get("/profile-options");
}

/** Replace the account's profile; answers with what was stored. */
export function saveProfile(answers: ProfileAnswers): Promise<InvestorProfile> {
  return send("PUT", "/profile", profileWrite(answers));
}
