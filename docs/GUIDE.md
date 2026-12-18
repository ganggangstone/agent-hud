# What works and what does not in Agent HUD

For people using Agent HUD, and for agents operating it on someone's behalf. [한국어](GUIDE.ko.md)

Evidence labels: **[measured]** run directly, **[docs]** official documentation, **[unverified]** not confirmed.

## Start here

HUD writes the skill and plugin switches for Claude Code. Groups also add skill links and instructions; after review and approval they can write project settings for Codex and Antigravity.

- **Switches** (Always, Only when you type /name, Excluded) write Claude Code's `skillOverrides` only.
- **Groups** switch Claude Code plugins and skills, place skill links in `.claude/skills` and `.agents/skills`, and apply optional Markdown instructions.
- **Header numbers** are computed by HUD. They are not a measurement of what a session actually loaded.
- Switch and plugin changes apply **from the next session**.

## By agent

| Agent | Turn a skill off from HUD | Add a skill with a group link | Instruction totals |
|---|---|---|---|
| Claude Code | Yes [measured] | Yes [measured] | Yes, including parent folders, `.claude/CLAUDE.md`, rules, the `AGENTS.md` fallback, `claudeMdExcludes` and `@` imports [measured] |
| Codex | After approval, HUD can hide all built-in skills when none is needed by the group and switch confirmed local plugins via project `.codex/config.toml`; an individual skill needs `-p`/`-c` [measured, 0.177.4] | Yes (`.agents/skills`) [docs] | Yes. Per folder from the Git root, with fallback names and the size limit [measured]. An empty `AGENTS.override.md` blocks `AGENTS.md` in the same folder [measured] |
| Antigravity | For skills outside an applied group, after preview and approval, using project `.agents/skills.json` exclusions; tracked files need individual approval [agy 1.5.32 and 1.6.0, ACP] | Yes (`.agents/skills`) [docs], but a link pointing outside the working folder is read only when agy is started with `--add-dir <parent of the link target>`; HUD shows a command to copy [measured with `agy acp`, interactive UI unchecked] | Yes. Instructions in the start folder and `always_on` rules [measured], global instructions and rules [docs] |
| Cursor | No | Yes, but it also reads global folders, so it cannot be split per project [docs] | Partial. Root `AGENTS.md` only [unverified: rule file totals, [#35](../../../issues/35)] |
| Copilot | No | Yes, but it also reads global folders, so it cannot be split per project [docs] | Partial. `.github/copilot-instructions.md` and root `AGENTS.md` only [unverified: [#35](../../../issues/35)] |

**Related documents:** documents mentioned by path or link in an instruction file appear under that file in the Instructions tab (folded into one row when there are more than three). They are read only when needed, so they are not in the startup totals. They are found automatically from the text and may be wrong, and only `.md`, `.mdc` and `.txt` files inside the instruction file's folder or the project are shown.

Codex applies project settings only in trusted projects. Tracked files require individual approval; clearing the group restores HUD-owned values. A plugin disabled in user settings stays off unless you explicitly select it for enabling in the preview. Remote plugins and plugin app and MCP effects are unverified.

File approval confirms that the current plan still matches the preview fingerprint; it does not establish that a person approved it. The approval dialog asks for a separate checkbox for each tracked file, and its changes appear in Git diff. When delegating to AI, be aware it can approve on your behalf and review the diff yourself.

Without approval values, `/api/activate`, `agent-hud apply` and MCP can still apply the Claude group, but they return an agy/Codex plan and do not write `.agents/skills.json`, `.agents/plugins.json` or `.codex/config.toml`. The 15-second worktree loop does not write those settings; it applies skill links and does not return an agy/Codex plan. The HUD sends approval through HTTP (`agy_approval`, or `agy_approvals` for worktrees); the CLI accepts `--agy-fingerprint` and `--approve-agy-files`, or `--repo --agy-approvals-json` for per-worktree approvals. A local request without an `Origin` header is accepted when the host is valid. A program or AI on the same computer can obtain and submit these values and can also edit the files directly: the approval guards against unintended HUD writes, not access by local processes.

For a plugin disabled in user settings, the regular single-project CLI has no `codex_enable` option. The HUD exposes an individual checkbox; HTTP approval values and the CLI's `--repo --agy-approvals-json` can also carry `codex_enable`. MCP exposes no approval parameter.

For explicitly selected agy plugins, HUD also writes approved exclusions in `.agents/plugins.json` and restores only its own entries. CLI-global skills and individual plugin skills are not hidden by skill-name exclusions. Additional plugin paths from `entries` or `inherits` block plugin writes, and the interactive TUI has not been checked.

**Gemini CLI:** HUD has no separate row for it from v0.6.4. Unpaid and Google One users were moved to Antigravity CLI in June 2026. `GEMINI.md` is shown as an Antigravity file, and `.gemini/skills` and Gemini CLI settings are not read.

## Common mistakes

| What you try | What happens | Do this instead |
|---|---|---|
| Turn off a Codex skill with a switch | It stays on: the individual skill switch writes Claude Code settings only | Use Codex's own run arguments (`-p`/`-c`; the project `config.toml` ignores `skills.config`), or remove the project link |
| Turn off Codex instructions with `claudeMdExcludes` | Codex does not read this setting | Adjust Codex's own file layout |
| Turn off one skill inside a plugin | Not possible. `permissions.deny` does not reduce tokens either [measured] | Turn off the whole plugin |
| Tick "let other agents use it" when `.agents/skills` is a linked folder | The write is blocked, as a safeguard [measured] | Use a real folder with per-skill links |
| Keep different skills with the same name in `.claude` and `.agents` | They show as separate rows, but each tool reads different content | Use different names |
| Create a project skill named like a global skill | Claude Code uses the global skill first [docs] | Use a different name |

## For agents

The HUD server is at `http://127.0.0.1:41717`. If it is not running, tell the user instead of starting it yourself.

**Read-only**

```bash
curl -s "http://127.0.0.1:41717/api/state?project=<absolute path>"   # all panels as JSON
agent-hud groups                                                      # list groups
agent-hud worktrees [folder]                                          # skill state across worktrees
agent-hud --help                                                      # usage
agent-hud --version                                                   # version
```

**Changes files: only when the user asks**

```bash
agent-hud groups save <name> [folder] # saves current skill and plugin switches as a new group
agent-hud apply <name> [folder]    # applies task instructions, links and Claude Code settings
agent-hud apply --off [folder]      # removes managed instructions and links, restoring settings
agent-hud apply <name|--off> --repo [folder] # apply or clear across the repository’s current worktrees
agent-hud worktrees apply [folder]  # adds the saved skill set
```

Repository-wide application starts from a checkout root and reports failures per worktree. It applies to the current worktrees. Run it again to include a checkout created later.

**Do not**

- Run `agent-hud` without arguments just to check something. It starts the server and does not return in the foreground.
- Change settings through `POST /api/*`. These are internal routes for the page and may change.
- Edit `modes.json` or `settings.local.json` first when one of the commands above does the job.
- Use the real data folder for experiments. Separate it with `AGENT_HUD_HOME` and `AGENT_HUD_PORT`.

**After a change**

1. Read the project's values again from `/api/state`.
2. Tell the user that switch and plugin changes need a new session.
3. If the real effect matters, check with `/context` inside Claude Code.

### Ask the agent instead

Replace the placeholders in these prompts before sending them.

**Share instructions and skills between Codex and Claude Code in one project.** Use this after installing HUD to align an existing project's setup.

```text
In <absolute project folder>, identify the instructions Codex and Claude Code load and the actual source folders for <skills to share>. Propose keeping common instructions in the root AGENTS.md and importing them with @AGENTS.md from the root CLAUDE.md. Preserve existing instructions and Claude-specific text. Flag AGENTS.override.md, exclusions, and same-name skills with different sources. Show how to use HUD to link each selected skill's original folder, including its references, into .agents/skills and .claude/skills. Keep global settings as they are and wait for my approval before editing files. After applying, verify the instructions and skills each agent loads in a new session.
```

**Load a skill body at Claude Code session start.** Use this when every new session in one project needs the full text.

```text
In <absolute project folder>, add a Claude Code SessionStart hook to .claude/settings.local.json that prints the body of <project-relative path to SKILL.md> at session start. Preserve the existing hooks and leave global settings alone.
```

File changed: `<project>/.claude/settings.local.json`.

**Prepare a persistent Codex skill exclusion.** Use this when the skill should be excluded across projects.

```text
For <exact skill name or absolute SKILL.md path>, show the skills.config entry that would exclude it across Codex projects, and tell me which config.toml file it belongs in. Preserve the order of existing rules. Wait for my approval before writing any global settings.
```

File changed after approval: `$CODEX_HOME/config.toml` or `~/.codex/config.toml` if `CODEX_HOME` is unset.

## Connect an agent with MCP

MCP is optional. Install the SDK in a dedicated Python environment and point the client to the same data folder the dashboard uses. Run the installed copy of `server.py` so both use the same version.

MCP returns an agy and Codex change preview but cannot approve or write those settings. Review and approve changes in the HUD or CLI. The HUD has a checkbox for enabling a user-disabled plugin; HTTP and `--repo --agy-approvals-json` can also send that selection, as described above.

```bash
python3 -m venv ~/.agent-hud-mcp
~/.agent-hud-mcp/bin/python -m pip install 'mcp>=1.28,<2'
```

Register a stdio server named `agent-hud` in your client. For an `install.sh` install, the following is the command and its arguments. Use absolute paths in the client's configuration.

```text
command = /Users/your-name/.agent-hud-mcp/bin/python
args = ["/Users/your-name/.claude/tools/agent-hud/server.py", "mcp"]
```

The script uses its own folder as the default data directory. For a different installation or checkout, set `AGENT_HUD_HOME` in the MCP server's environment to the dashboard's data folder. Find it in the [data location guide](../CONTRIBUTING.md#where-its-data-lives).

- `list_task_groups()` lists configured groups.
- `get_task_group(name)` returns the saved definition with its instructions, members and pinned skill sources.
- `create_task_group(name, instructions="")` saves a new definition with optional Markdown. Pick a new name.
- `edit_task_group(name, action, ...)` edits an existing definition. For `action="instructions"`, supply Markdown in `instructions` or an empty string to clear it. Use `add`, `remove` or `exclude` with `member` and `kind` (`skill` or `plugin`). `exclude` keeps the member in the definition but applies the group without it. To pin a known source while adding a skill, pass `source`. Use `manual` or `always` with the skill's `member` name to change how it is invoked; either one also brings an excluded skill back (for an excluded plugin, use `always` with `kind="plugin"`). To change one skill inside a member plugin, pass `plugin` (`name@marketplace`) and the skill folder as `member` with `manual`, `always` or `exclude`.
- `get_active_task_group(project)` returns the recorded assignment, instruction status and last application result.
- `set_active_task_group(project, task_group)` applies a named group. Pass JSON `null` to unassign. Call it when the user asks to change the project.

Create or edit a shared definition when the user requests it. Each project uses the saved definition the next time you apply it.

Pass the absolute path of a project already registered in Agent HUD. When Codex asks to approve the tool call, review the project and group before approving it. Open a new session to verify the effective instructions and skills.

## Updating

```bash
brew update && brew upgrade agent-hud && brew services restart agent-hud
```

Without `brew update` the tap stays old and the new version is not found [measured]. The update notice checks once a day, so it can lag right after a release.

## Not confirmed yet

Behaviour that still needs measuring is collected in [#35](../../../issues/35). If anything here differs from what you see, please open an issue.
