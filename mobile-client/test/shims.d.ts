// Minimal declarations for the node built-ins the tests use. No @types packages are installed,
// so the zero-dependency install stays as it is.
declare module "node:test" {
  export function test(name: string, fn: () => unknown | Promise<unknown>): void;
  export function before(fn: () => unknown | Promise<unknown>): void;
  export function after(fn: () => unknown | Promise<unknown>): void;
}

declare module "node:assert/strict" {
  interface Assert {
    (value: unknown, message?: string): asserts value;
    equal(actual: unknown, expected: unknown, message?: string): void;
    deepEqual(actual: unknown, expected: unknown, message?: string): void;
    ok(value: unknown, message?: string): asserts value;
    notEqual(actual: unknown, expected: unknown, message?: string): void;
    rejects(fn: () => Promise<unknown>, check?: (err: unknown) => boolean): Promise<void>;
  }
  const assert: Assert;
  export default assert;
}

declare module "node:child_process" {
  interface ChildLike {
    readonly pid?: number;
    readonly stderr: { on(event: "data", cb: (chunk: { toString(): string }) => void): unknown };
    kill(signal?: string): boolean;
    once(event: "exit", cb: (code: number | null) => void): unknown;
  }
  export function spawn(
    command: string,
    args: string[],
    options: { cwd?: string; env?: Record<string, string | undefined>; stdio?: ["ignore", "ignore", "pipe"] },
  ): ChildLike;
}

declare module "node:net" {
  interface ServerLike {
    listen(port: number, host: string, cb: () => void): unknown;
    address(): { port: number } | string | null;
    close(cb: () => void): unknown;
  }
  export function createServer(): ServerLike;
}

declare const process: { env: Record<string, string | undefined>; argv: string[] };
