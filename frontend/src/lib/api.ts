// Typed client for the local backend. The per-run token is injected into index.html by the server.
const meta = document.querySelector<HTMLMetaElement>('meta[name="localsearch-token"]')?.content ?? "";
export const TOKEN = meta && !meta.startsWith("__") ? meta : (import.meta.env.VITE_LOCALSEARCH_TOKEN ?? "dev");

export type Mode = "hybrid" | "keyword" | "semantic";
export type Part = [string, boolean]; // [text, highlighted]
export interface Snippet { chunk_id: number | null; page: number | null; heading: string | null; text: Part[] }
export interface Result {
  id: number; name: string; path: string; folder: string; kind: string; mtime: number;
  matched: string[]; score: number; snippets: Snippet[];
}
export interface Status {
  phase: string; scanned: number; queued: number; embedded_pending: number; semantic: boolean;
  errors: number; files?: number; chunks?: number; embedded?: number; last_indexed: string | null;
  recent?: { path: string; result: string; at: number }[];
  ocr?: string;
}
export interface Preview {
  id: number; name: string; path: string; kind: string; ext: string; size: number; mtime: number;
  status: string; error: string | null; truncated: boolean;
  chunks: { id: number; ord: number; page: number | null; heading: string | null; text: string }[];
}

export interface Settings {
  roots: string[]; ignore: string[]; max_file_mb: number; semantic: boolean; semantic_min_similarity: number;
  ocr_engine: "auto" | "tesseract" | "rapidocr" | "off"; ocr_languages: string[];
  config_file?: string; data_dir?: string; ocr_active?: string; model?: string;
}

async function call<T>(path: string, init: RequestInit = {}, signal?: AbortSignal): Promise<T> {
  const res = await fetch(path, { ...init, signal, headers: { "x-token": TOKEN, ...(init.headers ?? {}) } });
  if (!res.ok) {
    const body = await res.text();
    let detail = body;
    try { detail = JSON.parse(body).detail ?? body; } catch { /* plain text */ }
    throw new Error(typeof detail === "string" ? detail : `${res.status} ${body}`);
  }
  return res.json() as Promise<T>;
}

export const api = {
  search: (q: string, mode: Mode, signal?: AbortSignal) =>
    call<{ results: Result[]; semantic: boolean }>(`/api/search?${new URLSearchParams({ q, mode, limit: "30" })}`, {}, signal),
  recent: (signal?: AbortSignal) => call<{ results: Result[] }>("/api/recent?limit=25", {}, signal),
  preview: (id: number, signal?: AbortSignal) => call<Preview>(`/api/preview/${id}`, {}, signal),
  status: () => call<Status>("/api/status"),
  open: (id: number, reveal = false) => call(`/api/open/${id}?reveal=${reveal}`, { method: "POST" }),
  reindex: () => call("/api/reindex", { method: "POST" }),
  thumbUrl: (id: number, mtime: number) => `/api/thumb/${id}?token=${encodeURIComponent(TOKEN)}&v=${Math.floor(mtime)}`,
  config: () => call<Settings>("/api/config"),
  saveConfig: (changes: Partial<Settings>) =>
    call<Settings & { changed: string[] }>("/api/config", {
      method: "PUT", body: JSON.stringify(changes), headers: { "content-type": "application/json" },
    }),
  problems: () => call<{ errors: { id: number; name: string; path: string; error: string }[]; counts: { kind: string; status: string; n: number }[] }>("/api/problems"),
  fileUrl: (id: number) => `/api/file/${id}?token=${encodeURIComponent(TOKEN)}`,
  events: (onStatus: (s: Status) => void) => {
    const es = new EventSource(`/api/events?token=${encodeURIComponent(TOKEN)}`);
    es.onmessage = (e) => onStatus(JSON.parse(e.data));
    return () => es.close();
  },
};

export function terms(q: string): string[] {
  return q.replace(/\b\w+:\S+/g, " ").replace(/"/g, " ").split(/\s+/).filter((t) => t.length > 1);
}

export function relTime(sec: number): string {
  const d = (Date.now() / 1000 - sec);
  if (d < 60) return "just now";
  if (d < 3600) return `${Math.floor(d / 60)} min ago`;
  if (d < 86400) return `${Math.floor(d / 3600)} h ago`;
  if (d < 86400 * 7) return `${Math.floor(d / 86400)} d ago`;
  return new Date(sec * 1000).toLocaleDateString(undefined, { day: "2-digit", month: "short", year: "numeric" });
}

export function fmtSize(b: number): string {
  if (b < 1024) return `${b} B`;
  if (b < 1024 ** 2) return `${(b / 1024).toFixed(0)} KB`;
  return `${(b / 1024 ** 2).toFixed(1)} MB`;
}
