// Typed client for the Swasthya Sakhi FastAPI backend.

export type StageStatus = "pending" | "running" | "done" | "flagged" | "error" | "skipped";

export interface StageMetric {
  label: string;
  value: string;
  kind?: "ok" | "flag" | null;
}

export interface StageInfo {
  name: string;
  order: number;
  description: string;
  status: StageStatus;
  elapsed: number | null;
  note: string;
  metrics: StageMetric[];
}

export interface Pause {
  kind: "flag" | "error" | "intake_qa";
  stage: string;
  detail: string;
}

export interface MaternalRisk {
  tier: "high" | "moderate" | "low" | "unknown";
  tier_label: string;
  action: string;
  patient_message?: string;
  worker_action?: string;
  reasons: string[];
  red_flags: string[];
  parameters: { name: string; value: string; status: string }[];
  danger_signs: { question: string; answer: string; flag: boolean }[];
  pmsma_rules?: { id: string; condition: string; evidence: string }[];
  mandatory_missing?: string[];
  assessment_complete?: boolean;
  confirm_fields?: string[];
  gestational_age: string | null;
  reviewed: boolean;
  source: string;
  guideline?: string;
}

export interface Faithfulness {
  score: number;
  ok: boolean;
  parse_error: string | null;
  issues: string[];
}

// The pipeline's SessionContext, serialized. Sub-shapes kept loose on purpose.
export interface Ctx {
  session_id: string;
  lang: string;
  uploads: any[];
  ocr: { raw_text: string; engine: string | null; fields: any[] } | null;
  image_tags: any[];
  summary: { version: number; content: any } | null;
  interpretations: any[];
  questions: any[];
  answers: any[];
  audio_out: any[];
  report: { version: number; sha256: string | null; content: any } | null;
  audit: { ts: string; actor: string; action: string; detail: string | null }[];
}

export interface Snapshot {
  session_id: string;
  lang: string;
  env: string;
  device: string;
  stages: StageInfo[];
  next_idx: number;
  total_stages: number;
  paused: Pause | null;
  done: boolean;
  ctx: Ctx;
  derived: {
    faithfulness: Faithfulness | null;
    recovered: string[];
    narrative_review: string[];
    maternal_risk: MaternalRisk | null;
  };
}

export interface Readiness {
  ready: boolean;
  warming: boolean;
  loaded: string[];
  unavailable: string[];
  seconds: number | null;
  sessions: number;
}

async function j<T>(r: Response): Promise<T> {
  if (!r.ok) {
    // The backend returns { error: { type, message, detail? } }; fall back to
    // text so an old/unexpected response still yields something readable.
    let msg = `HTTP ${r.status}`;
    try {
      const body = await r.json();
      msg = body?.error?.message || body?.detail || JSON.stringify(body);
    } catch {
      try { msg = (await r.text()) || msg; } catch { /* keep default */ }
    }
    throw new Error(msg);
  }
  return r.json() as Promise<T>;
}

export const api = {
  createSession: (lang: string) =>
    fetch("/api/session", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ lang }),
    }).then(j<Snapshot>),

  getSession: (sid: string) => fetch(`/api/session/${sid}`).then(j<Snapshot>),

  getReady: () => fetch("/api/ready").then(j<Readiness>),

  upload: (sid: string, files: File[]) => {
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f));
    return fetch(`/api/session/${sid}/upload`, { method: "POST", body: fd }).then(j<Snapshot>);
  },

  runStage: (sid: string) =>
    fetch(`/api/session/${sid}/run-stage`, { method: "POST" }).then(j<Snapshot>),

  answer: (sid: string, questionId: string, blob: Blob, filename: string) => {
    const fd = new FormData();
    fd.append("question_id", questionId);
    fd.append("file", blob, filename);
    return fetch(`/api/session/${sid}/answer`, { method: "POST", body: fd }).then(j<Snapshot>);
  },

  resume: (sid: string, action: "continue" | "stop" | "retry") =>
    fetch(`/api/session/${sid}/resume`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ action }),
    }).then(j<Snapshot>),
};

export const fileUrl = (path: string) => `/api/file?path=${encodeURIComponent(path)}`;
