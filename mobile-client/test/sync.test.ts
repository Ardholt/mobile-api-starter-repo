import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { ApiClient, ApiError, MemoryStorage, OpQueue, SyncEngine } from "../src/index.js";
import { freePort, startApi, type LiveApi } from "./helpers.js";
import type { StockItem } from "../src/types.js";

let api: LiveApi;

before(async () => {
  api = await startApi();
});

after(async () => {
  await api.stop();
});

const item = (qty: number): StockItem => ({ sku: "CND-IVY-200", title: "Ivory candle, 200 g", qty, price_pence: 1450 });

async function loggedIn(user: string, pass: string): Promise<ApiClient> {
  const client = new ApiClient(api.baseUrl);
  await client.login(user, pass);
  return client;
}

test("an offline write is applied on the server when the queue is flushed", async () => {
  const client = await loggedIn("stock-tester", "stock-pass-1");
  const engine = new SyncEngine(client, new OpQueue(new MemoryStorage()));
  await engine.pull("retail-stock");
  engine.write("retail-stock", "stk-001", item(50));
  assert.equal(engine.pending, 1);
  assert.equal(engine.get("retail-stock", "stk-001")?.version, 1, "local copy shows the write at once");

  const report = await engine.flush();
  assert.deepEqual(
    { applied: report.applied, pending: report.pending, offline: report.offline },
    { applied: 1, pending: 0, offline: false },
  );
  const server = await client.getRecord("retail-stock", "stk-001");
  assert.equal(server.version, 2);
  assert.equal((server.data as StockItem).qty, 50);
});

test("a retried op with the same id is replayed by the server and not applied twice", async () => {
  const client = await loggedIn("stock-tester", "stock-pass-1");
  const queue = new OpQueue(new MemoryStorage());
  const engine = new SyncEngine(client, queue);
  await engine.pull("retail-stock");
  const opId = engine.write("retail-stock", "stk-002", item(20));

  // The server applies the write, but the app dies before it removes the op from the queue.
  const first = await client.putRecord("retail-stock", "stk-002", { base_version: 1, data: item(20) }, opId);
  assert.equal(first.status, 200);

  const report = await engine.flush();
  assert.equal(report.replayed, 1);
  assert.equal(report.applied, 0);
  assert.equal((await client.getRecord("retail-stock", "stk-002")).version, 2, "version moved once, not twice");
});

test("offline writes stay queued when the server cannot be reached, and survive a restart", async () => {
  const storage = new MemoryStorage();
  const live = await loggedIn("stock-tester", "stock-pass-1");
  const deadClient = new ApiClient(`http://127.0.0.1:${await freePort()}`);
  deadClient.setToken(live.accessToken ?? "");
  const engine = new SyncEngine(deadClient, new OpQueue(storage));
  // The record is known from an earlier pull (version 1), so the writes can chain from it.
  engine.local.set("retail-stock/stk-003", { id: "stk-003", version: 1, data: item(0) });
  engine.write("retail-stock", "stk-003", item(3));
  engine.write("retail-stock", "stk-003", item(4));

  const report = await engine.flush();
  assert.equal(report.offline, true);
  assert.equal(report.pending, 2);

  // A new process reads the same storage and sees the same queue.
  const reopened = new OpQueue(storage);
  assert.equal(reopened.length, 2);
  assert.equal(reopened.all()[1]?.baseVersion, 2, "second write chains from the first");
});

test("a stale write is a conflict: the server copy wins by default and the local write is dropped", async () => {
  const clientA = await loggedIn("stock-tester", "stock-pass-1");
  const clientB = await loggedIn("stock-tester", "stock-pass-1");
  const engineA = new SyncEngine(clientA, new OpQueue(new MemoryStorage()));
  const engineB = new SyncEngine(clientB, new OpQueue(new MemoryStorage()));
  await engineA.pull("retail-stock");
  await engineB.pull("retail-stock");

  engineA.write("retail-stock", "stk-004", item(9));
  engineB.write("retail-stock", "stk-004", item(8));
  assert.equal((await engineB.flush()).applied, 1);

  const report = await engineA.flush();
  assert.equal(report.conflicts, 1);
  assert.equal(report.pending, 0);
  assert.equal(engineA.conflicts.length, 1);
  assert.equal(engineA.conflicts[0]?.server?.version, 2);
  assert.equal((engineA.get("retail-stock", "stk-004")?.data as StockItem).qty, 8, "local cache shows the server copy");
});

test("a retry resolver resubmits the conflicting write on top of the server version", async () => {
  const clientA = await loggedIn("stock-tester", "stock-pass-1");
  const clientB = await loggedIn("stock-tester", "stock-pass-1");
  const engineB = new SyncEngine(clientB, new OpQueue(new MemoryStorage()));
  const engineA = new SyncEngine(clientA, new OpQueue(new MemoryStorage()), (conflict) => ({
    action: "retry",
    data: { ...(conflict.local as StockItem), qty: (conflict.server?.data as StockItem).qty + 1 },
  }));
  await engineA.pull("retail-stock");
  await engineB.pull("retail-stock");

  engineA.write("retail-stock", "stk-005", item(100));
  engineB.write("retail-stock", "stk-005", item(30));
  await engineB.flush();

  const report = await engineA.flush();
  assert.equal(report.conflicts, 1);
  assert.equal(report.applied, 1);
  const server = await clientA.getRecord("retail-stock", "stk-005");
  assert.equal(server.version, 3);
  assert.equal((server.data as StockItem).qty, 31);
});

test("a rejected op is dropped and counted, so it does not block the queue behind it", async () => {
  const client = await loggedIn("stock-tester", "stock-pass-1");
  const engine = new SyncEngine(client, new OpQueue(new MemoryStorage()));
  engine.write("retail-stock", "stk-090", { ...item(1), qty: -1 });
  engine.write("retail-stock", "stk-091", item(2));
  const report = await engine.flush();
  assert.equal(report.rejected, 1);
  assert.equal(report.applied, 1);
  assert.equal(report.pending, 0);
  await assert.rejects(
    () => client.getRecord("retail-stock", "stk-090"),
    (err: unknown) => err instanceof ApiError && err.status === 404,
  );
});

test("queued writes behind a conflict do not overwrite the server copy", async () => {
  const clientA = await loggedIn("stock-tester", "stock-pass-1");
  const clientB = await loggedIn("stock-tester", "stock-pass-1");
  const engineA = new SyncEngine(clientA, new OpQueue(new MemoryStorage()));
  const engineB = new SyncEngine(clientB, new OpQueue(new MemoryStorage()));
  await engineA.pull("retail-stock");
  await engineB.pull("retail-stock");

  engineA.write("retail-stock", "stk-006", item(10));
  engineA.write("retail-stock", "stk-006", item(11));
  engineB.write("retail-stock", "stk-006", item(70));
  await engineB.flush();

  const report = await engineA.flush();
  assert.deepEqual(
    { conflicts: report.conflicts, applied: report.applied, pending: report.pending },
    { conflicts: 1, applied: 0, pending: 0 },
  );
  assert.equal((engineA.conflicts[0]?.local as StockItem).qty, 11, "the conflict carries the latest local data");
  const server = await clientA.getRecord("retail-stock", "stk-006");
  assert.equal(server.version, 2);
  assert.equal((server.data as StockItem).qty, 70);
});

test("a refused create does not stop later writes to the same record", async () => {
  const client = await loggedIn("stock-tester", "stock-pass-1");
  const engine = new SyncEngine(client, new OpQueue(new MemoryStorage()));
  engine.write("retail-stock", "stk-092", { ...item(1), qty: -1 });
  engine.write("retail-stock", "stk-092", item(2));
  const queued = await engine.flush();
  assert.deepEqual(
    { rejected: queued.rejected, applied: queued.applied, conflicts: queued.conflicts },
    { rejected: 1, applied: 1, conflicts: 0 },
  );

  engine.write("retail-stock", "stk-093", { ...item(1), qty: -1 });
  await engine.flush();
  engine.write("retail-stock", "stk-093", item(3));
  const later = await engine.flush();
  assert.deepEqual({ rejected: later.rejected, applied: later.applied }, { rejected: 0, applied: 1 });
});
