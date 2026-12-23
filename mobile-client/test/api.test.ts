import { after, before, test } from "node:test";
import assert from "node:assert/strict";
import { ApiClient, ApiError, NetworkError } from "../src/index.js";
import { freePort, startApi, type LiveApi } from "./helpers.js";

let api: LiveApi;

before(async () => {
  api = await startApi();
});

after(async () => {
  await api.stop();
});

test("login with the right password gives an authenticated client", async () => {
  const client = new ApiClient(api.baseUrl);
  assert.equal(client.authenticated, false);
  await client.login("stock-tester", "stock-pass-1");
  assert.equal(client.authenticated, true);
});

test("a wrong password is an ApiError with status 401", async () => {
  const client = new ApiClient(api.baseUrl);
  await assert.rejects(
    () => client.login("stock-tester", "wrong"),
    (err: unknown) => err instanceof ApiError && err.status === 401,
  );
});

test("listAll walks every page of the cursor and returns all records", async () => {
  const client = new ApiClient(api.baseUrl);
  await client.login("ops-tester", "ops-pass-1");
  const page = await client.getPage("retail-stock", { limit: 4 });
  assert.equal(page.items.length, 4);
  assert.notEqual(page.next_cursor, null);
  const all = await client.listAll("retail-stock", 2);
  assert.equal(all.length, 6);
  assert.deepEqual(
    all.map((r) => r.id),
    [...all.map((r) => r.id)].sort(),
  );
});

test("reading a vertical the user cannot access is an ApiError with status 403", async () => {
  const client = new ApiClient(api.baseUrl);
  await client.login("stock-tester", "stock-pass-1");
  await assert.rejects(
    () => client.listAll("field-jobs"),
    (err: unknown) => err instanceof ApiError && err.status === 403,
  );
});

test("an unreachable server is a NetworkError, not an ApiError", async () => {
  const dead = new ApiClient(`http://127.0.0.1:${await freePort()}`);
  await assert.rejects(
    () => dead.login("stock-tester", "stock-pass-1"),
    (err: unknown) => err instanceof NetworkError,
  );
});
