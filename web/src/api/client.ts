/**
 * Typed fetch wrapper for the Cairn API (core owns this file).
 *
 *   import { api, ApiError } from "@/api/client";
 *   const ds = await api.get<Page<Dataset>>(`/projects/${slug}/datasets`, { q, limit: 50 });
 *   await api.post<Dataset>(`/projects/${slug}/datasets`, body);
 *
 * Paths are relative to /api. Errors throw ApiError {status, detail}. A 401 on a write
 * (not logged in) fires the "cairn:unauthorized" window event; the app then sends the user to /login.
 */

export class ApiError extends Error {
  status: number;
  detail: string;
  body: unknown;

  constructor(status: number, detail: string, body?: unknown) {
    super(detail);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export type QueryValue = string | number | boolean | null | undefined | Array<string | number>;
export type QueryParams = Record<string, QueryValue>;

export const API_BASE = "/api";

/** Build "/api/path?x=1" from a path and params (empty values are left out; arrays are joined by ","). */
export function apiUrl(path: string, params?: QueryParams): string {
  const url = path.startsWith("/api") ? path : `${API_BASE}${path.startsWith("/") ? "" : "/"}${path}`;
  if (!params) return url;
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    qs.set(key, Array.isArray(value) ? value.join(",") : String(value));
  }
  const s = qs.toString();
  return s ? `${url}?${s}` : url;
}

function detailFrom(body: unknown, fallback: string): string {
  if (body && typeof body === "object" && "detail" in body) {
    const d = (body as { detail: unknown }).detail;
    if (typeof d === "string") return d;
    if (Array.isArray(d) && d.length && typeof d[0] === "object" && d[0] && "msg" in d[0]) {
      return String((d[0] as { msg: unknown }).msg);
    }
  }
  return fallback;
}

async function request<T>(method: string, path: string, opts: { params?: QueryParams; body?: unknown; form?: FormData; signal?: AbortSignal } = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  let body: BodyInit | undefined;
  if (opts.form) {
    body = opts.form;
  } else if (opts.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(opts.body);
  }
  let res: Response;
  try {
    res = await fetch(apiUrl(path, opts.params), { method, headers, body, credentials: "same-origin", signal: opts.signal });
  } catch (err) {
    if ((err as Error).name === "AbortError") throw err;
    throw new ApiError(0, "Cannot reach the server. Check your connection.");
  }
  if (res.status === 204) return undefined as T;
  const text = await res.text();
  let data: unknown = undefined;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const err = new ApiError(res.status, detailFrom(data, res.statusText || `Error ${res.status}`), data);
    if (res.status === 401 && method !== "GET") {
      window.dispatchEvent(new CustomEvent("cairn:unauthorized", { detail: err }));
    }
    throw err;
  }
  return data as T;
}

export const api = {
  get: <T>(path: string, params?: QueryParams, signal?: AbortSignal) => request<T>("GET", path, { params, signal }),
  post: <T>(path: string, body?: unknown, params?: QueryParams) => request<T>("POST", path, { body: body ?? {}, params }),
  put: <T>(path: string, body?: unknown) => request<T>("PUT", path, { body: body ?? {} }),
  patch: <T>(path: string, body?: unknown) => request<T>("PATCH", path, { body: body ?? {} }),
  del: <T = void>(path: string, params?: QueryParams) => request<T>("DELETE", path, { params }),
  /** multipart upload: api.upload(`/projects/${slug}/attachments`, formData) */
  upload: <T>(path: string, form: FormData) => request<T>("POST", path, { form }),
};

/** Human message for any error (ApiError or other). */
export function errorMessage(err: unknown): string {
  if (err instanceof ApiError) return err.detail;
  if (err instanceof Error) return err.message;
  return "Something went wrong.";
}
