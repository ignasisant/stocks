// The snapshot `backoffice.collect.snapshot()` writes, as the page reads it.

/** A device and its live sessions; `device` is "" when the browser gave no name. */
export type Device = {
  device: string;
  sessions: number;
  created: number;
  seen: number;
};

export type Book = {
  transactions: number;
  positions: number;
  tickers: string[];
  error?: boolean;
};

export type TimelineEvent = {
  ts: string;
  event: string;
  page: string;
  broker?: string;
  device?: string;
  kind?: string;
  vote?: string;
};

export type Note = {
  ts: string;
  kind: string;
  text: string;
  stars: number | null;
  page: string;
  id?: string;
  /** Null on a rating without words; absent in a snapshot from before it. */
  status?: NoteStatus | null;
};

export type NoteStatus = "pending" | "doing" | "done";

/** An answer the account rated; `vote` is "up" or "down". */
export type Rating = {
  ts: string;
  vote: string;
  reason: string;
  text: string;
  question: string;
  answer: string;
  provider: string;
};

export type Setup = {
  /** Buy zones armed or hit in the journal. */
  buy_zones: number;
  /** Lines in the entry checklist. */
  checklist: number;
  /** Exit rules armed or hit in the journal. */
  exit_rules: number;
  plan: boolean;
  /** The daily summary (on by default). */
  briefing: boolean;
};

export type User = {
  id: string;
  email: string;
  label: string;
  /** A test or demo account: listed, never counted. */
  test: boolean;
  /** `label` was rebuilt from the folder name, the account has no prefs left. */
  guessed: boolean;
  /** Logged under a "u_…" pseudonym no known account resolved to. */
  pseudonym: boolean;
  first_seen: string;
  estimated: boolean;
  source: string;
  heard: string;
  /** As typed in the wizard; empty when not given. */
  name: string;
  birth: string;
  /** Two-letter code, "" when unknown; `country_from` says how it is known. */
  country: string;
  country_from: "tax" | "zone" | "";
  timezone: string;
  /** "" while the account keeps the default. */
  currency: string;
  /** "" follows the browser. */
  language: string;
  last_login: string;
  devices: Device[];
  push: number;
  /** What the reader set up; null when the account's folder was not read. */
  setup: Setup | null;
  import: { at: string; broker: string; rows: number } | null;
  book: Book;
  /** No folder in the data read: the local copy is stale, or the account is gone. */
  gone: boolean;
  /** No folder in the bucket itself: the account was deleted. */
  deleted: boolean;
  last_active: string;
  active_days_7: number;
  active_days_30: number;
  active_days: string[];
  launches: number;
  /** Statements sent to be read, imported or not, in the window. */
  uploads: number;
  /** Marks on the way to a book: the first screen, and what was chosen on it. */
  entry: ("gate" | "type" | "later" | "lite" | "look")[];
  /** The first-run wizard; null when the logs have none of it. */
  wizard: Wizard | null;
  /** A real account that signed up inside the window. */
  joined: boolean;
  chats: number;
  tokens: number;
  usd: number;
  unpriced: number;
  imports: { ts: string; broker: string; first: boolean }[];
  /** The last file read had problems and none has been read cleanly since. */
  import_error: ImportError | null;
  pages: Record<string, number>;
  ai_by_day: { day: string; chats: number; tokens: number }[];
  timeline: TimelineEvent[];
  thumbs_up: number;
  thumbs_down: number;
  feedback: Note[];
  ratings: Rating[];
  /** What broke for them; {} when nothing did, null when it was not read.
   * Absent in a snapshot from before it. */
  faults?: Partial<Faults> | null;
  /** What the owner did about it, kept on this machine. */
  followup?: Followup | null;
};

export type FaultKind = "timeout" | "network" | "error" | "freeze";

export type Fault = { ts: string; kind: FaultKind; what: string };

export type Faults = Record<FaultKind | "slow", number> & {
  /** The ones that broke something (never "slow"), newest first, capped. */
  recent: Fault[];
};

export type Followup = {
  /** When it was last marked as looked after; "" when it is not. */
  handled: string;
  note: string;
};

export type Wizard = {
  /** Reached the end, left by "skip setup", or stopped at `at`. */
  state: "done" | "skipped" | "left";
  /** The last screen it was shown before that. */
  at: string;
  shown: string[];
  /** Questions passed over and never answered. */
  skipped: string[];
};

export type ImportError = {
  ts: string;
  /** What read the file: a broker, "llm" (the AI) or "" when nothing did. */
  broker: string;
  imported: number;
  flagged: number;
  rejected: number;
  skipped: number;
};

export type Day = {
  day: string;
  active: number;
  signups: number;
  chats: number;
  tokens: number;
  imports: number;
};

export type Totals = {
  /** Real accounts: tests left out, and deleted ones when read from the bucket. */
  accounts: number;
  /** Of the real ones, those with a folder in the accounts read. */
  with_files: number;
  deleted: number;
  tests: number;
  /** Unresolved log pseudonyms: activity counted, accounts not. */
  pseudonyms: number;
  dau: number;
  wau: number;
  mau: number;
  new_7d: number;
  new_30d: number;
  imported: number;
  chats: number;
  tokens: number;
  usd: number;
  unpriced: number;
  /** Accounts that imported something in this window. */
  imported_period?: number;
  /** The same measures over the window before, for the KPI comparisons. */
  prev?: Prev;
};

export type Prev = {
  accounts: number;
  dau: number;
  wau: number;
  mau: number;
  new_7d: number;
  new_30d: number;
  imported: number;
  chats: number;
  tokens: number;
};

export type LogsStatus = {
  status: "ok" | "truncated" | "error";
  error: string;
  oldest: string;
  fetched: number;
  lines: number;
};

/** What the window's signups went on to do. */
export type Funnel = {
  signups: number;
  /** Finished the first-run wizard. */
  wizard: number;
  /** Opened the import page, or have a book in. */
  opened: number;
  imported: number;
  asked: number;
  /** Signups whose first week is over, the only ones `returned` can count. */
  eligible: number;
  returned: number;
};

/** Signups of one week (Monday); cell k = active in their own k-th week. */
export type Cohort = {
  week: string;
  size: number;
  weeks: { eligible: number; active: number; open: boolean }[];
};

/** Signups in the window by their signup tag; "" is no tag. */
export type Origin = { source: string; signups: number };

/**
 * The landing's page views in the window, people apart from automated fetches.
 * Absent on a snapshot built before visits existed; `status: "error"` when the
 * log read failed, and then nothing else is set.
 */
export type Visits = {
  status: "ok" | "truncated" | "error";
  error: string;
  days?: number;
  /** Views a browser made from outside the app. */
  human?: number;
  /** Views the app itself sent back to the landing (own referrer): not acquisition. */
  from_app?: number;
  /** Views web.attribution guessed were a script (not a proof, so not "crawlers"). */
  automated?: number;
  /** Outside human views whose referrer is a search engine's results page. */
  search?: number;
  /** Human views from TikTok, by tag or by referrer host. Absent on older snapshots. */
  tiktok?: number;
  /** The part of `tiktok` that carried the tag (the rest has only the referrer). */
  tiktok_tagged?: number;
  daily?: { day: string; human: number; automated: number }[];
  /** Human views per campaign token: the key the signups carry too. */
  by_source?: { source: string; views: number }[];
  /** The same views per day, aligned to `daily`. Absent on older snapshots. */
  by_source_daily?: Record<string, number[]>;
};

/** How the app held up: what browsers and the server reported, aggregated. */
export type Health = {
  status: "ok" | "truncated" | "error";
  error: string;
  days?: number;
  /** p50/p75/p95 in ms (a score for CLS); `good` is the % the browser rated good. */
  vitals?: {
    metric: string;
    n: number;
    p50: number | null;
    p75: number | null;
    p95: number | null;
    good: number;
  }[];
  freezes?: {
    total: number;
    /** Accounts that met at least one. */
    users: number;
    p50_ms: number | null;
    p95_ms: number | null;
    by_page: { page: string; n: number; p95_ms: number | null }[];
    by_ua: { ua: string; n: number }[];
    blamed: { where: string; n: number }[];
  };
  calls?: {
    total: number;
    users: number;
    /** Those with a call that never answered. Absent on older snapshots. */
    lost_users?: number;
    by_outcome: { slow: number; timeout: number; network: number };
    top: { path: string; outcome: string; n: number }[];
  };
  errors?: {
    total: number;
    users: number;
    /** The window errors are counted over: the last week, not the whole span. */
    days: number;
    /** Errors from tabs on a build older than the live one, left out of `total`. */
    old_build: number;
    top: { exc: string; error: string; page: string; n: number }[];
  };
  /** Heap and DOM of tabs by age: growth along the rows is a leak. */
  tabs?: {
    minutes: number;
    n: number;
    heap_p50: number | null;
    heap_p95: number | null;
    dom_p95: number | null;
  }[];
  server?: { last: { at: string; used_mb: number; limit_mb: number | null } | null };
  daily?: {
    day: string;
    freezes: number;
    failed: number;
    errors: number;
    mem_peak_mb: number | null;
  }[];
};

export type Snapshot = {
  today: string;
  days: number;
  totals: Totals;
  daily: Day[];
  users: User[];
  generated_at: string;
  source: "bucket" | "local";
  logs: LogsStatus;
  /** Whether the cookie secret was here to resolve log pseudonyms. */
  unmasked: boolean;
  feedback_error: string;
  funnel: Funnel;
  cohorts: Cohort[];
  origins: Origin[];
  visits?: Visits;
  /** Absent on a snapshot built before health existed. */
  health?: Health;
  /** "/home" → "Inicio": the app's menu names. */
  sections: Record<string, string>;
  /** Up to when the news were read; "" before the first time. */
  seen?: string;
};

export type RefreshStatus = {
  running: boolean;
  step: string;
  elapsed: number;
  error: string;
};

/** The snapshot, or null while the first one is still being built. */
export async function loadSnapshot(): Promise<Snapshot | null> {
  const res = await fetch("/api/snapshot");
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(`snapshot: HTTP ${res.status}`);
  return (await res.json()) as Snapshot;
}

export async function markNote(id: string, status: NoteStatus): Promise<void> {
  const res = await fetch(`/api/feedback/${encodeURIComponent(id)}/status`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ status }),
  });
  if (!res.ok) throw new Error(`feedback: HTTP ${res.status}`);
}

export async function saveFollowup(
  id: string,
  change: { handled?: boolean; note?: string },
): Promise<Followup> {
  const res = await fetch(`/api/accounts/${encodeURIComponent(id)}/followup`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
  if (!res.ok) throw new Error(`followup: HTTP ${res.status}`);
  return (await res.json()) as Followup;
}

export async function markSeen(at: string): Promise<void> {
  const res = await fetch("/api/seen", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ at }),
  });
  if (!res.ok) throw new Error(`seen: HTTP ${res.status}`);
}

export async function startRefresh(): Promise<RefreshStatus> {
  const res = await fetch("/api/refresh", { method: "POST" });
  if (!res.ok) throw new Error(`refresh: HTTP ${res.status}`);
  return (await res.json()) as RefreshStatus;
}

export async function refreshStatus(): Promise<RefreshStatus> {
  const res = await fetch("/api/status");
  if (!res.ok) throw new Error(`status: HTTP ${res.status}`);
  return (await res.json()) as RefreshStatus;
}
