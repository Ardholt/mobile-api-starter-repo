import { ApiError, ApiClient, NetworkError } from "./api.js";
import { OpQueue } from "./queue.js";
import type { QueuedOp } from "./queue.js";
import type { RecordEnvelope, VerticalData, VerticalSlug } from "./types.js";

export interface Conflict {
  opId: string;
  vertical: VerticalSlug;
  recordId: string;
  local: unknown;
  server: RecordEnvelope | null;
}

/** keep-server drops the local write. retry sends new data based on the server version. */
export type ConflictDecision = { action: "keep-server" } | { action: "retry"; data: unknown };
export type ConflictResolver = (conflict: Conflict) => ConflictDecision | Promise<ConflictDecision>;

export interface FlushReport {
  applied: number;
  replayed: number;
  conflicts: number;
  rejected: number;
  pending: number;
  offline: boolean;
}

const keyOf = (vertical: string, id: string): string => `${vertical}/${id}`;

/**
 * Local cache plus write queue. Writes apply locally at once and wait in the queue until flush()
 * can reach the server. flush() stops at the first network failure and keeps the rest.
 */
export class SyncEngine {
  readonly local = new Map<string, RecordEnvelope<unknown>>();
  readonly conflicts: Conflict[] = [];
  private readonly client: ApiClient;
  private readonly queue: OpQueue;
  private readonly resolve: ConflictResolver;

  constructor(client: ApiClient, queue: OpQueue, resolve: ConflictResolver = () => ({ action: "keep-server" })) {
    this.client = client;
    this.queue = queue;
    this.resolve = resolve;
  }

  get pending(): number {
    return this.queue.length;
  }

  get(vertical: VerticalSlug, id: string): RecordEnvelope<unknown> | undefined {
    return this.local.get(keyOf(vertical, id));
  }

  /** Pull every record of one vertical into the local cache. Records with queued writes are left alone. */
  async pull<K extends VerticalSlug>(vertical: K): Promise<number> {
    const records = await this.client.listAll(vertical);
    for (const rec of records) {
      if (this.queuedFor(vertical, rec.id).length === 0) this.local.set(keyOf(vertical, rec.id), rec);
    }
    return records.length;
  }

  /** Apply a write locally and queue it. Returns the op id. */
  write<K extends VerticalSlug>(vertical: K, id: string, data: VerticalData[K]): string {
    const base = this.expectedVersion(vertical, id);
    const opId = crypto.randomUUID();
    this.queue.enqueue({ opId, vertical, recordId: id, baseVersion: base, data });
    this.local.set(keyOf(vertical, id), { id, version: base ?? 0, data });
    return opId;
  }

  /**
   * The version this write should expect on the server. If an earlier write to the same record is
   * still queued, that write will have produced the next version, so chain from it.
   */
  private expectedVersion(vertical: VerticalSlug, id: string): number | null {
    const earlier = this.queuedFor(vertical, id);
    const last = earlier[earlier.length - 1];
    if (last !== undefined) return (last.baseVersion ?? 0) + 1;
    // Version 0 marks a local create the server has not accepted, so it is still a create.
    return this.local.get(keyOf(vertical, id))?.version || null;
  }

  private queuedFor(vertical: VerticalSlug, id: string): QueuedOp[] {
    return this.queue.all().filter((op) => op.vertical === vertical && op.recordId === id);
  }

  /** Chain queued writes that have not been sent yet from a new starting version. */
  private rechain(ops: readonly QueuedOp[], from: number | null): void {
    let base = from;
    for (const op of ops) {
      this.queue.replace(op.opId, { ...op, baseVersion: base });
      base = (base ?? 0) + 1;
    }
  }

  async flush(): Promise<FlushReport> {
    const report: FlushReport = { applied: 0, replayed: 0, conflicts: 0, rejected: 0, pending: 0, offline: false };
    for (;;) {
      const op = this.queue.all()[0];
      if (op === undefined) break;
      try {
        await this.send(op, report);
      } catch (err) {
        if (err instanceof NetworkError) {
          report.offline = true;
          break;
        }
        throw err;
      }
    }
    report.pending = this.queue.length;
    return report;
  }

  private async send(op: QueuedOp, report: FlushReport): Promise<void> {
    const key = keyOf(op.vertical, op.recordId);
    let result;
    try {
      result = await this.client.putRecord(
        op.vertical,
        op.recordId,
        { base_version: op.baseVersion, data: op.data as VerticalData[typeof op.vertical] },
        op.opId,
      );
    } catch (err) {
      if (err instanceof ApiError && (err.status === 403 || err.status === 422)) {
        // The server will never accept this op as sent. Drop it and count it, so it does not block the queue.
        this.queue.remove(op.opId);
        // The refused write never happened, so the writes behind it start where it did.
        const later = this.queuedFor(op.vertical, op.recordId);
        this.rechain(later, op.baseVersion);
        if (later.length === 0 && op.baseVersion === null) this.local.delete(key);
        report.rejected += 1;
        return;
      }
      throw err;
    }

    if (result.status === 409) {
      await this.settleConflict(op, result.conflict.server, report);
      return;
    }

    this.local.set(key, result.record);
    this.queue.remove(op.opId);
    if (result.replayed) report.replayed += 1;
    else report.applied += 1;
  }

  /**
   * Every write queued for the record was made without seeing the server copy, so they are settled
   * together. Sending the later ones on their own could overwrite a change this client never saw.
   */
  private async settleConflict(
    op: QueuedOp,
    server: RecordEnvelope | null,
    report: FlushReport,
  ): Promise<void> {
    const key = keyOf(op.vertical, op.recordId);
    const stale = this.queuedFor(op.vertical, op.recordId);
    const conflict: Conflict = {
      opId: op.opId,
      vertical: op.vertical,
      recordId: op.recordId,
      local: (stale[stale.length - 1] ?? op).data,
      server,
    };
    this.conflicts.push(conflict);
    report.conflicts += 1;
    if (server) this.local.set(key, server);
    else this.local.delete(key);

    const decision = await this.resolve(conflict);
    const staleIds = new Set(stale.map((queued) => queued.opId));
    // Writes made while the resolver was running have seen the server copy and stay queued.
    const newer = this.queuedFor(op.vertical, op.recordId).filter((queued) => !staleIds.has(queued.opId));
    for (const id of staleIds) {
      if (id !== op.opId) this.queue.remove(id);
    }
    if (decision.action === "retry") {
      // A retry is a new write: new op id, based on the server copy's version.
      this.queue.replace(op.opId, {
        opId: crypto.randomUUID(),
        vertical: op.vertical,
        recordId: op.recordId,
        baseVersion: server?.version ?? null,
        data: decision.data,
      });
      this.rechain(newer, (server?.version ?? 0) + 1);
      if (newer.length === 0) {
        this.local.set(key, { id: op.recordId, version: server?.version ?? 0, data: decision.data });
      }
    } else {
      this.queue.remove(op.opId);
      this.rechain(newer, server?.version ?? null);
    }
  }
}
