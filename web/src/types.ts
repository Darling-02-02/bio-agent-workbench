export type User = {
  id: number;
  email: string;
  name: string;
  balance: number;
  is_admin?: boolean;
  created_at?: string;
  github_login?: string;
  avatar_url?: string;
  auth_provider?: string;
};

export type SubAgentSpec = {
  id: string;
  name: string;
  agent_id: string;
  persona: string;
};

export type Session = {
  id: string;
  title: string;
  model: string;
  compute: string;
  agent_auto: boolean;
  sop_id?: string;
  selected_skills: string[];
  sub_agents?: SubAgentSpec[];
  parent_session_id?: string;
  work_dir?: string;
  effective_work_dir?: string;
  created_at?: string;
  updated_at?: string;
};

export type Message = {
  id: number;
  role: "user" | "assistant";
  content: string;
  thinking: string;
  model?: string | null;
  created_at?: string;
};

export type Skill = {
  id: string;
  name: string;
  category: string;
  author: string;
  builtin: boolean;
  tags: string[];
  description: string;
  body?: string;
  created_at?: string;
};

export type SkillsBundle = {
  total: number;
  categories: { name: string; count: number }[];
  skills: Skill[];
};

export type AgentInfo = {
  custom?: boolean;
  id: string;
  label: string;
  available: boolean;
  hint?: string;
  path?: string;
};

export type ModelInfo = {
  id: string;
  label: string;
  owned_by?: string;
  context?: number;
  discount?: string;
  available?: boolean;
  hint?: string;
};

export type ComputeInfo = {
  kind?: string;
  host_id?: string;
  id: string;
  label: string;
  note?: string;
};

export type EnvInfo = {
  id: string;
  name: string;
  kind: string;
  langs: string[];
  path?: string;
  status?: string;
};

export type TaskInfo = {
  id: string;
  session_id?: string | null;
  name: string;
  status: string;
  kind: string;
  started_at: string;
  finished_at?: string | null;
  duration?: string | null;
  env?: string | null;
  log: string;
};

export type LitProject = {
  id: string;
  name: string;
  keywords: string[];
  mode: string;
  count: number;
  years: string;
  status: string;
  created_at: string;
};

export type LitReport = {
  id: string;
  project_id: string;
  pmid?: string;
  title: string;
  authors: string;
  journal: string;
  year: string;
  abstract: string;
  summary: string;
  methods: string;
  findings: string[];
  boundary: string;
  url: string;
  created_at?: string;
};

export type LedgerItem = {
  id: number;
  kind: string;
  amount: number;
  balance_after: number;
  note: string;
  created_at: string;
};

export type PromptItem = {
  id: number;
  scene: string;
  key: string;
  label: string;
  body: string;
  updated_at: string;
};

export type ToastItem = {
  id: number;
  text: string;
  type?: "info" | "warn" | "bad" | "ok";
};

export type SshAuthType = "agent" | "password" | "key_file" | "key_text" | "config";
export type SshHost = {
  id: string;
  name: string;
  alias?: string;
  host: string;
  port: number;
  username: string;
  identity_file: string;
  source: "manual" | "config";
  auth_type?: SshAuthType;
  proxy_jump?: string;
  proxyjump?: string;
  has_password?: boolean;
  has_passphrase?: boolean;
  has_private_key?: boolean;
  work_dir: string;
  conda_env: string;
  note: string;
};
export type SshProbe = { ok: boolean; latency_ms: number; system: Record<string, string>; tools: {name: string; available: boolean; path: string}[]; conda_envs: string[]; tbtools_jars: string[]; guards?: Record<string, boolean>; raw_error?: string };
export type RemoteEntry = {name: string; is_dir: boolean; size: number; mtime: number; perms: string};

export type SopBlueprint = {
  id: string;
  name: string;
  description: string;
  default_env: string;
  deliverables: string[];
  sample_command: string;
};

export type SopProject = {
  id: string;
  name: string;
  ssh_host_id: string;
  remote_root: string;
  local_work_dir?: string;
  sop_template: string;
  isolation_mode: string;
  env_spec: string;
  max_mem_gb: number;
  max_threads: number;
  max_pull_mb: number;
  auto_plot_prompt?: string;
  created_at?: string;
};

export type SopJob = {
  id: string;
  project_id?: string;
  stage?: string;
  command?: string;
  status: string;
  created_at?: string;
  updated_at?: string;
  log?: string;
  log_tail?: string;
  stdout?: string;
  stderr?: string;
  exit_code?: number | null;
};

export type DigestPaper = {
  pmid: string;
  title: string;
  authors: string;
  journal: string;
  year: string;
  doi: string;
  url: string;
  abstract: string;
  summary: string;
  methods: string;
  tier: string;
};

export type DigestIssue = {
  id: string;
  issue_date: string;
  title: string;
  groups: string[];
  keywords: string;
  items: DigestPaper[];
  markdown_body: string;
  wechat_html: string;
  push_status: string;
  created_at?: string;
};

export type DigestConfig = {
  enabled: boolean;
  push_time: string;
  journal_groups: string[];
  keywords: string;
  max_items: number;
  days_back: number;
  wechat_mp_appid: string;
  wechat_mp_secret_set: boolean;
  wechat_thumb_media_id: string;
  webhook_type: string;
  webhook_target_set: boolean;
  auto_push_channel: string;
};

export type JournalGroup = {
  id: string;
  label: string;
  journals: string[];
};
