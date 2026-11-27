// Shapes returned by the FastAPI backend (see backend/app/schemas.py).

export interface User {
  id: number;
  email: string;
  /** false in laptop mode (no login): the app skips the login screen and hides Sign out. */
  login_required: boolean;
}

export interface JobSummary {
  id: number;
  source: string;
  external_id: string;
  company_id: number | null;
  company_name: string;
  title: string;
  location: string | null;
  remote: boolean | null;
  employment_type: string | null;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string | null;
  apply_url: string | null;
  posted_at: string | null;
  first_seen_at: string;
  last_seen_at: string;
  active: boolean;
  duplicate_of_id: number | null;
  resolution: "pending" | "matched" | "linkedin_only" | null;
  resolved_job_id: number | null;
  snippet_only: boolean;
}

export interface JobDetail extends JobSummary {
  description: string;
  ats_type: string | null;
  dedupe_hash: string;
}

/** The LLM judge's answer (backend MatchJudgement). */
export interface Judgement {
  match_score: number;
  recommendation: "strong" | "possible" | "skip";
  level_fit: "good" | "stretch" | "too_senior" | "too_junior";
  matched_skills: string[];
  missing_skills: string[];
  sponsorship: "offered" | "not_offered" | "unknown";
  reasons: string[];
  ai_pick: boolean;
}

export interface Match {
  final_score: number | null;
  label: string | null;
  flags: string[];
  filter_reason: string | null;
  retrieval_score: number | null;
  rerank_score: number | null;
  taste_score: number | null;
  llm_result: Judgement | null;
  explore_role: string | null;
}

export type Thumb = "up" | "down";
export type FeedbackReason =
  | "too_senior"
  | "not_interested_field"
  | "company"
  | "location"
  | "other";
export type JobStatusValue = "saved" | "applied" | "hidden";

export interface Feedback {
  job_id: number;
  thumb: Thumb;
  reason: FeedbackReason | null;
  created_at: string;
}

export interface JobStatus {
  job_id: number;
  status: JobStatusValue;
  notes: string | null;
  updated_at: string;
}

export interface FeedItem {
  job: JobSummary;
  match: Match;
  feedback: Feedback | null;
  status: JobStatus | null;
}

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface SuggestedRole {
  role: string;
  liked_ai_picks: number;
}

export interface Profile {
  contact: { name: string | null; email: string | null; location: string | null };
  education: {
    school: string;
    degree: string | null;
    field: string | null;
    grad_date: string | null;
  }[];
  experiences: {
    title: string;
    company: string;
    start: string | null;
    end: string | null;
    kind: string;
  }[];
  skills: Record<string, string[]>;
  total_years_experience: number;
  level: string;
  target_roles: string[];
  related_roles: string[];
  needs_sponsorship: boolean | null;
}

export interface Resume {
  id: number;
  version: number;
  filename: string;
  content_type: string;
  status: "queued" | "parsing" | "parsed" | "failed";
  error: string | null;
  is_active: boolean;
  created_at: string;
  parsed_at: string | null;
  parsed_profile: Record<string, unknown> | null;
  overrides: Record<string, unknown>;
  profile: Profile | null;
  has_embedding: boolean;
}

export type Strictness = "hard" | "soft";
export type Mode = "focused" | "balanced" | "explore";

export interface DealBreakers {
  level: { stretch_years: number; strictness: Strictness };
  job_types: { allowed: string[]; strictness: Strictness };
  location: {
    locations: string[];
    remote_ok: boolean;
    hybrid_ok: boolean;
    onsite_ok: boolean;
    strictness: Strictness;
  };
  sponsorship: { needs_sponsorship: boolean; keep_unspecified: boolean; strictness: Strictness };
  exclusions: { companies: string[]; keywords: string[]; strictness: Strictness };
}

// A type (not an interface) so it fits Record<string, number> in rebalance().
export type Weights = {
  ai: number;
  retrieval: number;
  freshness: number;
  taste: number;
};

export interface Notifications {
  enabled: boolean;
  include_possible: boolean;
  quiet_hours: boolean;
  quiet_start: string; // "22:00"
  quiet_end: string;
  timezone: string;
}

export interface Settings {
  deal_breakers: DealBreakers;
  mode: Mode;
  weights: Weights;
  notifications: Notifications;
  use_learned_weights: boolean;
  user_edited: boolean;
  updated_at: string;
}

export interface Company {
  id: number;
  name: string;
  ats: string;
  ats_token: string;
  careers_url: string | null;
  tier: number;
  discovered_via: string;
  watch: boolean;
  enabled: boolean;
  last_polled_at: string | null;
  last_job_seen_at: string | null;
  consecutive_failures: number;
}

export interface CompaniesSummary {
  total: number;
  enabled: number;
  by_ats: Record<string, number>;
  by_tier: Record<string, number>;
  by_discovered_via: Record<string, number>;
  discovery_queue: Record<string, number>;
}

/** Collection numbers in a run's stats (the matcher's numbers are in `funnel`). */
export interface CollectionStats {
  companies_polled?: number;
  companies_not_due?: number;
  feeds_polled?: number;
  jobs_fetched?: number;
  new?: number;
  updated?: number;
  deactivated?: number;
  boards_discovered?: number;
  failures?: number;
}

export interface Schedule {
  id: number;
  name: string;
  cron: string;
  timezone: string;
  scope: string;
  enabled: boolean;
  last_run_at: string | null;
}

export interface Funnel {
  embedded?: number;
  fetched?: number;
  passed_filters?: number;
  hidden?: number;
  retrieved?: number;
  reranked?: number;
  judged?: number;
  llm_calls?: number;
  judge_skipped_budget?: number;
  strong?: number;
  possible?: number;
}

export interface Run {
  id: number;
  schedule_id: number | null;
  trigger: string;
  scope: string;
  status: string;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  error: string | null;
  stats: { funnel?: Funnel } & CollectionStats & Record<string, unknown>;
}

export interface AgentRun {
  id: number;
  agent: string;
  target: string | null;
  status: string;
  duration_ms: number | null;
  items_in: number | null;
  items_out: number | null;
  error: string | null;
  created_at: string;
}

export interface Answer {
  question: string;
  answer: string;
}

export interface EasyApplyHelp {
  why_fit: string;
  answers: Answer[];
}

/** A LinkedIn job not found on any company board (the LinkedIn to-do tab). */
export interface TodoItem {
  job: JobDetail;
  match: Match | null;
  score: number | null;
  provisional: boolean;
  status: JobStatus | null;
  helper: EasyApplyHelp | null;
}

export interface PushConfig {
  configured: boolean;
  public_key: string;
  subscriptions: number;
}

// ---------- M9: learned weights and Insights ----------

export interface Explanation {
  feature: string;
  coefficient: number;
  direction: "up" | "down";
  text: string;
}

export interface RankingModel {
  trained_at: string;
  n_ratings: number;
  n_train: number;
  n_val: number;
  features: string[];
  coefficients: number[];
  metrics: {
    model_auc: number | null;
    hand_auc: number | null;
    learned_weights_auc: number | null;
    train_likes: number;
    val_likes: number;
  };
  accepted: boolean;
  reason: string;
}

export interface Learning {
  use_learned_weights: boolean;
  active: "hand" | "learned";
  hand_weights: Weights;
  learned_weights: Weights | null;
  active_weights: Weights;
  model: RankingModel | null;
  explanation: Explanation[];
  ratings: number;
  min_ratings: number;
  new_since_model: number;
  retrain_after: number;
}

export interface Retrain {
  status: "trained" | "not_enough" | "one_class" | "skipped";
  reason: string;
  learning: Learning;
}

export type EvalStage = "retrieval" | "rerank" | "llm" | "final";

export interface EvalRun {
  id: number;
  created_at: string;
  source: string;
  n_labels: number;
  n_relevant: number;
  k: number;
  metrics: Partial<Record<EvalStage, { precision: number; ndcg: number; scored: number }>>;
}

export interface InsightRun {
  id: number;
  status: string;
  trigger: string;
  started_at: string | null;
  duration_s: number | null;
  funnel: Partial<Record<string, number | string>>;
  registry_total: number | null;
  registry_by_tier: Record<string, number>;
}

export interface Insights {
  runs: InsightRun[];
  eval: EvalRun | null;
  learning: Learning;
  spend: { month_usd: number; cap_usd: number; calls: number; failed_calls: number };
  registry: {
    total: number;
    enabled: number;
    by_tier: Record<string, number>;
    by_ats: Record<string, number>;
    by_discovered_via: Record<string, number>;
  };
}
