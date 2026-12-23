import type { ConflictBody, PageEnvelope, RecordEnvelope, VerticalData, VerticalSlug, WriteBody } from "./types.js";

/** The server answered with a non-2xx status that is not a conflict. */
export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, body: unknown) {
    super(`HTTP ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

/** The request never got an answer (offline, DNS failure, connection refused). */
export class NetworkError extends Error {
  constructor(cause: unknown) {
    super("network request failed");
    this.name = "NetworkError";
    this.cause = cause;
  }
}

export type PutResult<T> =
  | { status: 200 | 201; replayed: boolean; record: RecordEnvelope<T> }
  | { status: 409; replayed: boolean; conflict: ConflictBody };

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export class ApiClient {
  private token: string | null = null;
  private readonly baseUrl: string;
  private readonly fetchImpl: FetchLike;

  constructor(baseUrl: string, fetchImpl: FetchLike = (input, init) => fetch(input, init)) {
    this.baseUrl = baseUrl.replace(/\/+$/, "");
    this.fetchImpl = fetchImpl;
  }

  get authenticated(): boolean {
    return this.token !== null;
  }

  get accessToken(): string | null {
    return this.token;
  }

  /** Reuse a token from an earlier login, for example after a restart while offline. */
  setToken(token: string): void {
    this.token = token;
  }

  async login(username: string, password: string): Promise<void> {
    const res = await this.request("/v1/auth/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    });
    const body = (await res.json()) as { access_token: string };
    this.token = body.access_token;
  }

  async getPage<K extends VerticalSlug>(
    vertical: K,
    opts: { cursor?: string | null; limit?: number } = {},
  ): Promise<PageEnvelope<VerticalData[K]>> {
    const params = new URLSearchParams({ limit: String(opts.limit ?? 20) });
    if (opts.cursor) params.set("cursor", opts.cursor);
    const res = await this.request(`/v1/${vertical}/records?${params.toString()}`, { headers: this.auth() });
    return (await res.json()) as PageEnvelope<VerticalData[K]>;
  }

  /** Walks every page with the cursor and returns all records in server order. */
  async listAll<K extends VerticalSlug>(vertical: K, pageSize = 100): Promise<RecordEnvelope<VerticalData[K]>[]> {
    const all: RecordEnvelope<VerticalData[K]>[] = [];
    let cursor: string | null = null;
    do {
      const page: PageEnvelope<VerticalData[K]> = await this.getPage(vertical, { cursor, limit: pageSize });
      all.push(...page.items);
      cursor = page.next_cursor;
    } while (cursor !== null);
    return all;
  }

  async getRecord<K extends VerticalSlug>(vertical: K, id: string): Promise<RecordEnvelope<VerticalData[K]>> {
    const res = await this.request(`/v1/${vertical}/records/${encodeURIComponent(id)}`, { headers: this.auth() });
    return (await res.json()) as RecordEnvelope<VerticalData[K]>;
  }

  /**
   * Create or update one record. A 409 is returned as a value, not thrown, because the caller
   * has to decide what to do with it. Any other non-2xx status throws ApiError.
   */
  async putRecord<K extends VerticalSlug>(
    vertical: K,
    id: string,
    body: WriteBody<VerticalData[K]>,
    idempotencyKey: string,
  ): Promise<PutResult<VerticalData[K]>> {
    const res = await this.request(`/v1/${vertical}/records/${encodeURIComponent(id)}`, {
      method: "PUT",
      headers: { ...this.auth(), "Content-Type": "application/json", "Idempotency-Key": idempotencyKey },
      body: JSON.stringify(body),
      expectConflict: true,
    });
    const replayed = res.headers.get("Idempotent-Replayed") === "true";
    const json = await res.json();
    if (res.status === 409) {
      return { status: 409, replayed, conflict: json as ConflictBody };
    }
    return { status: res.status as 200 | 201, replayed, record: json as RecordEnvelope<VerticalData[K]> };
  }

  private auth(): Record<string, string> {
    if (this.token === null) throw new Error("not logged in");
    return { Authorization: `Bearer ${this.token}` };
  }

  private async request(
    path: string,
    init: RequestInit & { expectConflict?: boolean } = {},
  ): Promise<Response> {
    const { expectConflict, ...rest } = init;
    let res: Response;
    try {
      res = await this.fetchImpl(`${this.baseUrl}${path}`, rest);
    } catch (cause) {
      throw new NetworkError(cause);
    }
    if (res.ok || (expectConflict === true && res.status === 409)) return res;
    throw new ApiError(res.status, await res.json().catch(() => null));
  }
}
