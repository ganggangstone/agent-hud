import { spawn } from "node:child_process";

export default function (pi) {
  let launcher = [process.env.AGENT_HUD_ACTIVITY_CLI || "agent-hud"];
  try {
    const configured = JSON.parse(process.env.AGENT_HUD_ACTIVITY_LAUNCHER || "null");
    if (Array.isArray(configured) && configured.length && configured.every(arg => typeof arg === "string")) {
      launcher = configured;
    }
  } catch {}
  const [command, ...args] = launcher;
  const events = [
    "session_start", "agent_start", "tool_execution_start",
    "tool_execution_end", "agent_settled", "session_shutdown",
  ];

  function publish(data) {
    return new Promise<void>((resolve) => {
      try {
        const child = spawn(command, [...args, "activity", "ingest", "pi"], {
          stdio: ["pipe", "ignore", "ignore"],
        });
        const timeout = setTimeout(() => child.kill(), 500);
        child.once("close", () => { clearTimeout(timeout); resolve(); });
        child.once("error", () => { clearTimeout(timeout); resolve(); });
        child.stdin.on("error", () => {});
        child.stdin.end(JSON.stringify(data));
      } catch {
        resolve();
      }
    });
  }

  let queue = Promise.resolve();
  let pending = 0;
  for (const name of events) {
    pi.on(name, (event, ctx) => {
      if (pending >= 32) return;
      const data = {
        hook_event_name: name,
        cwd: ctx.cwd,
        session_id: ctx.sessionManager.getSessionId(),
        tool_name: typeof event.toolName === "string" ? event.toolName : undefined,
        tool_use_id: typeof event.toolCallId === "string" ? event.toolCallId : undefined,
      };
      pending++;
      queue = queue.then(() => publish(data)).finally(() => { pending--; });
      if (name === "session_shutdown") return new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, 600);
        queue.finally(() => { clearTimeout(timer); resolve(); });
      });
    });
  }
}
