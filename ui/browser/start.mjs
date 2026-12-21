// 4.5.0, Lot 4: the throwaway server of the browser checks (host.py), as a child process: {url, stop()}.
// PYTHON: the interpreter that has the lexical packages of memory-os-ai (default: python3).
import { spawn } from "node:child_process";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

export async function start() {
  const child = spawn(process.env.PYTHON || "python3", ["-B", fileURLToPath(new URL("host.py", import.meta.url))],
    {stdio: ["pipe", "pipe", "inherit"]});
  const ended = new Promise((resolve) => child.once("exit", resolve));
  const first = createInterface({input: child.stdout})[Symbol.asyncIterator]().next();
  const line = await Promise.race([first, ended.then((code) => { throw new Error("host.py ended with " + code); })]);
  return {url: JSON.parse(line.value).url, stop: () => { child.stdin.end(); return ended; }};
}
