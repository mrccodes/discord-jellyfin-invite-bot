// Minimal Node module declarations for the tooling tests. The application
// tsconfig intentionally does not pull in @types/node (the SPA never runs in
// Node); these shims cover only the APIs the Vitest tooling test uses.

declare const process: {
  env: Record<string, string | undefined>;
  execPath: string;
};

declare module "node:child_process" {
  export interface SpawnSyncResult {
    status: number | null;
    stdout: string | null;
    stderr: string | null;
    error?: Error;
  }
  export function spawnSync(
    command: string,
    args?: readonly string[],
    options?: {
      cwd?: string;
      encoding?: "utf8";
      env?: Record<string, string | undefined>;
    },
  ): SpawnSyncResult;
}

declare module "node:crypto" {
  interface Hash {
    update(data: string, encoding: string): Hash;
    digest(encoding: string): string;
  }
  const crypto: {
    createHash(algorithm: string): Hash;
  };
  export default crypto;
}

declare module "node:fs" {
  interface Dirent {
    name: string;
    isFile(): boolean;
    isDirectory(): boolean;
  }
  const fs: {
    mkdtempSync(prefix: string): string;
    rmSync(target: string, options?: { recursive?: boolean; force?: boolean }): void;
    mkdirSync(target: string, options?: { recursive?: boolean }): void;
    writeFileSync(target: string, data: string, encoding?: string): void;
    readFileSync(target: string, encoding: string): string;
    readdirSync(target: string): string[];
    readdirSync(target: string, options: { withFileTypes: true }): Dirent[];
    existsSync(target: string): boolean;
    appendFileSync(target: string, data: string, encoding?: string): void;
  };
  export default fs;
}

declare module "node:os" {
  const os: {
    tmpdir(): string;
  };
  export default os;
}

declare module "node:path" {
  const path: {
    sep: string;
    join(...parts: string[]): string;
    resolve(...parts: string[]): string;
    dirname(target: string): string;
    relative(from: string, to: string): string;
  };
  export default path;
}

declare module "node:url" {
  export function fileURLToPath(url: string | URL): string;
  export function pathToFileURL(filePath: string): URL;
}
