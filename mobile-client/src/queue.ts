import type { VerticalSlug } from "./types.js";

/** The part of localStorage the queue needs. A file or keychain store can implement it too. */
export interface KeyValueStorage {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

export class MemoryStorage implements KeyValueStorage {
  private readonly items = new Map<string, string>();

  getItem(key: string): string | null {
    return this.items.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.items.set(key, value);
  }
}

export interface QueuedOp {
  /** Also sent as Idempotency-Key, so a repeat of the same op can never be applied twice. */
  opId: string;
  vertical: VerticalSlug;
  recordId: string;
  baseVersion: number | null;
  data: unknown;
}

/** FIFO queue of writes, saved to storage after every change so it survives a restart. */
export class OpQueue {
  private ops: QueuedOp[];
  private readonly storage: KeyValueStorage;
  private readonly key: string;

  constructor(storage: KeyValueStorage, key = "sync-queue") {
    this.storage = storage;
    this.key = key;
    const raw = storage.getItem(key);
    this.ops = raw === null ? [] : (JSON.parse(raw) as QueuedOp[]);
  }

  all(): readonly QueuedOp[] {
    return this.ops;
  }

  get length(): number {
    return this.ops.length;
  }

  enqueue(op: QueuedOp): void {
    this.ops = [...this.ops, op];
    this.save();
  }

  remove(opId: string): void {
    this.ops = this.ops.filter((op) => op.opId !== opId);
    this.save();
  }

  /** Swap one queued op for another in the same position (used when a conflict is retried). */
  replace(opId: string, next: QueuedOp): void {
    this.ops = this.ops.map((op) => (op.opId === opId ? next : op));
    this.save();
  }

  private save(): void {
    this.storage.setItem(this.key, JSON.stringify(this.ops));
  }
}
