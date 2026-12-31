<p align="center">
  <a href="README.md"><img src="https://img.shields.io/badge/English-selected-2ea44f?style=for-the-badge" alt="English"></a>
  <a href="README.ko.md"><img src="https://img.shields.io/badge/%ED%95%9C%EA%B5%AD%EC%96%B4-%EC%9D%BD%EA%B8%B0-555?style=for-the-badge" alt="한국어"></a>
</p>

<p align="center"><b>한국어 설명은 위의 <a href="README.ko.md">한국어</a> 버튼을 누르세요.</b></p>

<p align="center">
  <img src="docs/images/banner.svg" alt="Agent HUD" width="100%">
</p>

<p align="center">A local dashboard that shows what each of your coding agent sessions is doing, and which skills each project loads.</p>

<p align="center">
  <a href="https://ganggangstone.github.io/agent-hud/">Website</a> ·
  <a href="../../releases">Releases</a> ·
  <a href="../../issues">Issues</a>
</p>

<p align="center">
  <img src="docs/images/demo.gif" alt="Worktrees tab listing 20 sessions with their stages (All 20, Working 15, Awaiting approval 2), then sharing a skill with other agents and applying the frontend group, which cuts the skills read at session start from 60 to 6" width="880">
</p>

Videos: [monitoring agent sessions](https://youtu.be/CHid70kNNX0) · [skills and groups](https://youtu.be/SPbSJZsirQc)

When many agent sessions run across worktrees, it is hard to tell which one is working,
which one is waiting for your approval, and what each is working on. The **Worktrees** tab
lists every observed session in the project, grouped by worktree, with its state (working, awaiting
approval, idle), its current task, and the stages it has gone through (for example plan,
implement, test, review). Connect Codex, Claude Code, Antigravity CLI or Pi from **Overview**;
stages are recorded for Claude Code and Codex sessions.

Agent HUD also manages skills per project. One switch shares a skill with Codex and the
other agents. Save the plugins and skills a kind of work needs as a group and apply it to a
project; Claude Code then loads only those skills there.

Coding agents load the names and descriptions of available skills into the context at
the start of a session. Descriptions of skills the session never uses waste input tokens. On the developer's
machine, the names and descriptions of 60 skills totaled 18,938 characters, an estimated
5,000–9,000 tokens. `claude plugin disable <plugin> -s local` turns a plugin off for one
project, but only one plugin at a time, and nothing shows how many skills are still loaded.
Agent HUD shows how many skills each project loads.

## Quickstart (macOS)

If you use an AI coding agent, it can do the whole install for you. Paste this into
Claude Code, Codex, or whichever agent you use:

> Install Agent HUD from https://github.com/ganggangstone/agent-hud. Follow the "For AI agents" section of its README.

To do it yourself:

1. Install it with Homebrew. This puts an Agent HUD app in Applications and installs the
   `agent-hud` command.

   ```bash
   brew install --cask ganggangstone/tap/agent-hud-app
   ```

2. Open **Agent HUD** from Launchpad or Applications. The dashboard opens in your browser at
   <http://127.0.0.1:41717>. Add the project folder you work in with "+ add a folder" in the
   sidebar. If you use Claude Code, paste the hook setting the installer prints into
   `~/.claude/settings.json` and you can skip this: each folder you open a session in is
   added for you. Agent HUD does not search your disk for projects. The sidebar lists only
   folders added one of these two ways, so projects you opened before adding the hook need
   "+ add a folder" once.
3. Select a project and check the startup counts. In **Skills → Share skills**, connect the skills you need. Open **Instructions** to see the current files or use **Copy request to share instructions and skills** to review changes with an agent.
4. Choose **Save current switches as a group**, select project skills, and add task instructions if needed. **Apply** the saved group, then compare the results by agent and verify them in new sessions.

## Install

The command above installs two Homebrew packages: the `agent-hud` formula (the dashboard
and its command) and the `agent-hud-app` cask (an app icon that runs `agent-hud open`).
If you only want the command:

```bash
brew install ganggangstone/tap/agent-hud
brew services start agent-hud
```

Without Homebrew, clone the repository and run the install script:

```bash
git clone https://github.com/ganggangstone/agent-hud.git agent-hud && cd agent-hud
./install.sh
```

The install script copies Agent HUD to `~/.claude/tools/agent-hud/`
and registers a `launchd` service, so the dashboard
keeps running after you close terminals and restarts if the process exits. Homebrew
installs an `agent-hud` command and runs the same server with `brew services`.

Select a project and open **Overview** to observe Codex, Claude Code, Antigravity CLI, or Pi. Use **Connect** on an agent row to see the project-specific commands. [Connection guide](docs/specs/2026-11-30-live-activity.md#connection)

## For AI agents

Steps for an agent asked to install, open, or update Agent HUD on the user's Mac.

1. **Install.** If `brew` is available, run
   `brew install --cask ganggangstone/tap/agent-hud-app && brew services start agent-hud`.
   The first command installs the dashboard, its command line tool and an app icon. The second keeps it running from login and opens it in the browser. Otherwise clone this repository (for example to `~/agent-hud`) and run `./install.sh` in it; it creates `~/.local/bin/agent-hud` and explains how to add that directory to PATH if needed.
2. **Register sessions (Claude Code only).** Add a `SessionStart` hook to
   `~/.claude/settings.json`. Merge it into any hooks already there; do not replace them.
   The command is `nohup agent-hud --register "$PWD" >/dev/null 2>&1 & disown` for a Homebrew
   install, or `nohup python3 "$HOME/.claude/tools/agent-hud/server.py" --register "$PWD" >/dev/null 2>&1 & disown`
   for a cloned one.
3. **Open.** `agent-hud open` for a Homebrew install, or `open http://127.0.0.1:41717`.
   With the cask installed, tell the user they can reopen it any time from **Agent HUD** in
   Launchpad.
4. **Update.** Follow [Updating](#updating). For a cloned install you need the clone's folder;
   if you did not install it yourself, ask the user where it is. Tell the user which version
   was installed before and after.

Register the project first in the dashboard. Use `agent-hud` after installing with Homebrew or `install.sh`. Inspect `activity hooks PROVIDER`, merge the hook after approval, and run `activity enable PROVIDER PROJECT`; `groups save main PROJECT` saves the current Claude Code switches.

For settings the dashboard leaves to the agent, see [Ask the agent instead](docs/GUIDE.md#ask-the-agent-instead).

## What it shows

<p align="center">
  <img src="docs/images/groups.png" alt="Groups tab" width="560">
  <img src="docs/images/skills.png" alt="Skills tab: every skill with a badge per agent" width="560">
  <img src="docs/images/instructions.png" alt="Instructions tab" width="560">
</p>

- **Groups**: work-specific sets of skills, plugins and optional instructions. Applying a group to a project
  links the group's skills into that project's skill folders and turns on its plugins and
  skills. Every other plugin, and every skill outside a plugin, is turned off for Claude
  Code. Other projects are not changed.
- **Skills**: a fixed-column table (name, tokens, agents that can read it, state, share) of every installed skill,
  grouped into plugins, standalone skills and Codex plugin skills. A dot shows each agent that can read a skill in the selected project; grey means it can't.
  Filter chips above the table (All, Always, By name, Off, Codex global) show counts and filter the rows. Plugins have a segmented On / Off control for Claude Code.
  Standalone skills have Always, By name (hidden from Claude until you type `/name`) and Off; clicking a segment sets that state directly. A skill whose `SKILL.md` sets `disable-model-invocation: true` moves only between By name and Off.
  A skill with `skillOverrides: name-only` also shows a Name only segment. The share toggle at the end of a row links the skill into the other agents' folders.
- **Reference token counts**: next to each skill, and as a total for every skill Agent HUD
  found plus a total per agent. See [Token counts](#token-counts).
- **Header**: for the selected project, what each agent reads at the start of every session
  and sends again with every message: how many instruction files, how many skills, and about
  how many tokens the two add up to. Instruction files are counted in full; skills by name and
  description. Only files read at session start count, not instructions in subfolders. For Claude Code that includes
  parent-folder instructions, `.claude/CLAUDE.md`, rules and `@` imports, and leaves out files excluded by `claudeMdExcludes`
  and unapproved imports outside the project. Per-agent rules are in [docs/GUIDE.md](docs/GUIDE.md).
- **Instructions**: 31 kinds of instruction files in the project, such as
  `CLAUDE.md`, `AGENTS.md` and `.cursor/rules/`, with their size and modified time,
  plus the user-level `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md` and `~/.gemini/GEMINI.md`.
  It is a table with the agents that read each file, its state (read, referenced, missing) and a filter by scope. Files that read another file are nested under it, with the actual `@path` line or symlink arrow shown in the state column. Documents mentioned by path or link appear
  under the file as related documents (folded into one row when there are more than three); they are read only when needed and are not in the startup totals. This way you can see at a glance which files share one source and
  which stand alone and can drift. Agent HUD does not decide which file is the source of truth; one way to set that up
  is in [How do you keep instruction files in sync?](https://medium.com/@adventuresol/how-do-you-keep-instruction-files-agents-md-and-claude-md-in-sync-c335873b3966).

## Token counts

The Skills tab counts the tokens in each skill's name and description: the text
`name`, a line break, then `description` from `SKILL.md`, counted with the `o200k_base`
tokenizer. The skill body is not counted. These are reference counts made on your computer,
not any provider's own count or bill, and they do not say how many skills a session loaded.

- Every skill found is counted once, including plugins that are switched off and skills
  only Codex, Cursor, Copilot or Antigravity can see. A linked or identical skill in two folders is one skill; different content is counted separately.
- The per-agent figures count the skills each agent can see with the current settings, and
  add up the tokens of those that could be counted. Switching a plugin off, a skill off in `skillOverrides`, or setting `disable-model-invocation` removes it from Claude Code's
  total only; another agent that reads the skill through a link keeps it.
- If a skill's name or description is missing or unreadable, or its `---` frontmatter is not closed, it shows `tok n/a` and stays out of the token sum. Its folder name is not counted in place of the description. It still counts as a skill found and visible. When
  some skills are left out, the line reads "Measured subtotal ... N of M skills, not a full
  total" and the affected agents read "17 measured (3 of 4)"; with none counted it says
  "Not measured" rather than 0.

The dashboard itself needs nothing beyond Python. Counting uses the `tiktoken` package,
which you install once into a private folder next to `server.py` (or in `AGENT_HUD_HOME`):

```bash
agent-hud tokens setup                    # Homebrew
python3 server.py tokens setup            # a clone, from the clone's folder
```

This creates `tokenizer-venv/` and `tokenizer-cache/`, installs `tiktoken` from PyPI into
that venv with the Python that runs the command, and downloads the public `o200k_base`
vocabulary file once. Nothing global is installed and no skill text leaves your computer.
After that, counting runs offline. Until it is set up the tab says the count is not
measured and shows this command; it never shows an estimate. `./install.sh` runs the
setup too and carries on if it fails, and so does the dashboard's Update now button on a
Homebrew install when the counter is missing. If no `tiktoken` build exists for your newest Python,
run the command with an older one, for example `python3.13 server.py tokens setup`: if
`tokenizer-venv/` was made by another Python version, setup rebuilds it with the Python that
runs the command (only a folder that is already a venv is replaced; any other content stops
setup with an error).

## Concepts

| Concept | Belongs to |
|---|---|
| [Skill](#skill) | Every agent that follows the Agent Skills standard |
| [Instruction file](#instruction-file) | Each agent, with its own file name |
| [Plugin](#plugin) | Claude Code |
| [Group](#group) | Agent HUD |

### Skill

A folder with a `SKILL.md` file, following the [Agent Skills](https://agentskills.io)
standard. The five agents read the same format but look in different folders: in a
project, Claude Code reads `.claude/skills/`, Codex and Antigravity read `.agents/skills/` (Codex also reads `.codex/skills/`), and Cursor and Copilot read both `.claude/skills/` and `.agents/skills/`. Agent HUD links the skill into both
folders instead of copying it, so an agent reads the same copy whichever folder it looks in.
We checked that Claude Code, Codex and Copilot follow the link; Cursor is not checked yet. Antigravity (agy 1.5.32) did not read a link in the project's `.agents/skills/` that points outside the working folder (checked with `agy acp`, not yet in the interactive UI); it did read a real folder or a link that points inside the working folder.

A skill that isn't part of a plugin, whether in `~/.claude/skills/` or in the project, can
be switched off, or set to manual-only, per project. Agent HUD writes `skillOverrides`
(`off` or `user-invocable-only`) into the project's `.claude/settings.local.json`, which
only Claude Code reads. Manual-only keeps the skill in the `/` menu but out of the model's
context until you call it, the same effect as `disable-model-invocation: true` in the
skill's frontmatter, without editing the skill.

A skill inside a Claude Code plugin is read only by Claude Code, while that plugin is on (Codex and
Antigravity read their own plugins separately). The share toggle on the Skills tab links it into the
project's skill folders, so the other agents read it too (Antigravity under the link condition above),
and Claude Code reads it even with the plugin off.

### Instruction file

A markdown rules file an agent reads every session: `CLAUDE.md` for Claude Code,
`AGENTS.md` for Codex, Cursor and others, `.cursor/rules/` for Cursor,
`.github/copilot-instructions.md` for Copilot. Agent HUD lists these files and never
edits them.

### Plugin

A bundle of skills, subagents, commands and hooks, installed with
`claude plugin install`. The ON/OFF switch in Agent HUD writes `enabledPlugins` into the
selected project's `.claude/settings.local.json`, so other projects are not affected.

<a id="group"></a>

### Group

A named set of plugins, skills and optional instructions for work such as writing or
video editing. Groups exist only in Agent HUD and are stored in `modes.json`.

A group can hold plugin skills, skills in your user skill folders (`~/.claude/skills`,
`~/.agents/skills` and so on), and skills that live inside one of the projects in the
sidebar. For the last kind, other projects get a link to that project's folder, so moving or
deleting that project breaks the link. When skills share a name but differ in content, you pick
the file from the list.

<a id="setting-up-groups"></a>

## Setting up groups

1. In the Groups tab, click "+ New group".
2. Enter a name and choose the first plugin or skill. Leave the choice blank to start with instructions.
3. Add more plugins and skills, or choose **Instructions** and save Markdown. Each member has Always, By name and Off.
   Off keeps it in the group but applies the group without it. A plugin has Always and Off; open it to set each of its
   skills. Once any of its skills is By name or Off, applying the group switches the plugin off and links its remaining
   skills into `.claude/skills` (listed in the repository's `info/exclude`), so you call them `/name` instead of
   `/plugin:name`. The plugin's hooks, commands, agents and MCP servers are off too. Skills outside plugins are
   listed under their own fold, and picking Always or By name adds them. A skill whose name matches a Claude Code
   built-in skill is linked as `<plugin>-<skill>` so it does not hide the built-in. If an update removes a skill you set,
   the plugin stays split and the setting shows as Gone until you pick Always. Members that are no longer installed also
   show as Gone, and the card warns when this project does not manage `.claude/skills`.
4. Pick a project in the sidebar, then click "Apply" on a group in the Groups tab.

### Which agents it applies to

The group's skills are linked into the project skill folders used by the supported agents.
Agent HUD adds task instructions to the project file Codex reads. Claude Code reuses that
file when it already reads it and otherwise receives a project rule. Shared project instructions
may also be read by other tools. Saving a draft changes the group definition. Apply it again
to load the draft in a new session. Unassigning removes the text managed by Agent HUD.
Agent HUD's ON/OFF switches update Claude Code settings only. It does not manage other
agents' individual skill activation settings. Changing groups also adds or removes
project skill links, which can change the skills other agents discover.

The group card shows, per agent and per column, the current state on disk: automatic, already satisfied, approval needed, recovery needed, nothing to do, missing (apply again), needs a launch command, not managed in this folder, or not applied by HUD. If the saved group differs from the last apply, the column reads "changed · apply again" and no command is offered.

| | Group skills visible | Others outside the group hidden | Name only | Plugin on/off |
|---|---|---|---|---|
| Claude Code | Automatic | Automatic | Automatic | Automatic |
| Codex | Visible through links in the project's `.agents/skills` | Built-in skills can be hidden after approval; individual global skills need `codex -c` | Not applied by HUD | After plugin selection and approval, HUD writes project `.codex/config.toml` |
| Antigravity | Visible through a project-local link; external links may need `agy --add-dir` | After approval, HUD writes project `.agents/skills.json` exclusions | Not applied by HUD | After an explicit selection and approval, HUD writes project `.agents/plugins.json` exclusions |
| Cursor, Copilot | Skills are read | Not turned off by Agent HUD | – | – |

"Not applied by HUD" means Agent HUD does not write that setting yet. Some of these columns can be done with the CLI's own settings (below).

Under an applied group, the dashboard lists by agent the skills outside the group that are still read.
Codex can't disable individual global skills from project config, so a button copies a `codex -c ...` command that hides them for that run only. `-c` and `-p` merge with the user's existing rules, and `-c` wins on a conflict (codex-cli 0.177.4, measured), so the command lists only the rules that turn off skills still on.
When a group link points outside the working folder, a button copies an `agy --add-dir <parent folder of the link target> ...` command for Antigravity. Agent HUD only copies the command and never runs it; `agent-hud apply`, `apply --repo` and `groups` in a terminal, and the MCP `get_active_task_group` and `set_active_task_group`, give the same command.
The Codex count includes Codex plugins and built-in skills. After approval, HUD writes confirmed local plugin settings and, when no group member needs them, the built-in skill switch to `.codex/config.toml`. Codex applies them only in trusted projects. HUD protects plugins disabled in user settings unless you explicitly select them for enabling in the preview; tracked files require individual approval. Clearing the group restores HUD-owned values. Remote plugins and plugin app and MCP effects are unverified.

File approval checks that the plan still matches the preview; it does not prove a person approved it. A local program or AI can submit approval values, and can also edit these files directly, so this is a guard against unintended HUD writes, not a security boundary. When delegating to AI, know that it can approve on your behalf and review the diff yourself; the approval dialog requires a separate checkbox for each tracked file, whose changes appear in Git diff. See [the guide](docs/GUIDE.md#by-agent) for the HTTP and CLI paths.

What Agent HUD does not do differs from what each CLI can do with its own settings. Codex 0.177.4 can turn off plugins (`[plugins."name@market"] enabled`) and all built-in skills (`[skills.bundled] enabled = false`) from a trusted project's `.codex/config.toml`, but a single skill only with run arguments (`-p`, `-c`). Antigravity 1.5.32 drops global (`~/.gemini/config/skills`, `~/.agents/skills`), built-in and project skills from the model's list with a top-level `exclude` in the project's `.agents/skills.json`, and plugins with one in `.agents/plugins.json` (skills in `~/.gemini/antigravity-cli/skills` and a single skill inside a plugin stayed). It also follows `disable-model-invocation` in the frontmatter. After preview and approval, Agent HUD writes these project exclusions and restores only its own entries when the group is cleared. Tracked files require individual approval. Plugin paths configured through `entries` or `inherits` currently block plugin writes; CLI-global skills and individual plugin skills cannot be hidden by name exclusions. These effects were checked with `agy acp` in agy 1.5.32 and 1.6.0; the interactive UI has not been checked.

Choose the folders that get links per project in the Skills tab. If you don't choose, `.claude/skills` is used only when `~/.claude` exists. Without `.claude/skills`, groups don't write Claude Code settings either.
If you install Claude Code later, the dashboard lists the missing links and connects them only when you click.

The share toggle of a plugin skill links only into `.agents/skills`. Claude Code reads a link in `.claude/skills` separately from the plugin, so it is read even with the plugin off, and its own row has the switch.

If you use more than one agent, keep your skills in `~/.claude/skills` and link them with
groups. Codex and Antigravity do not read `~/.claude/skills`, so they read a skill only in the projects a group
linked it into (Antigravity under the link condition above), and Claude Code can switch it per project. A skill in `~/.agents/skills` is
read by Codex and Antigravity in every project. Cursor and Copilot read both folders
everywhere, so they can't be split per project.

The same from a terminal (`agent-hud` instead of `python3 …/server.py` if you installed
with Homebrew):

```bash
python3 ~/.claude/tools/agent-hud/server.py groups          # list groups
python3 ~/.claude/tools/agent-hud/server.py apply dev       # apply "dev" to the current folder
python3 ~/.claude/tools/agent-hud/server.py apply --off     # remove managed instructions and skill links, then restore settings
```

See the [MCP setup](docs/GUIDE.md#connect-an-agent-with-mcp) to query or change a group from an agent.

You can also edit `modes.json` directly. A value written as a single list is a group with
plugins only.

```json
{
  "dev": {
    "plugins": ["some-plugin@some-marketplace"],
    "skills": ["some-skill"],
    "instructions": "Run the focused tests after each change."
  },
  "video": ["video-tools@local"]
}
```

Plugin names must match the names on the Skills tab, including the
`@marketplace` part. A skill name is the skill's folder name. The dashboard picks up the
saved file on its next refresh, so you don't need to restart anything.

## Behavior across projects and sessions

One server runs on the computer and every project uses it. Opening or closing terminals
does not restart the server or change its port.

In **Skills**, expand **Worktrees in this repository** to see checkouts of
the same Git repository. Select skills, directories and worktrees, preview the paths,
then add missing skills. Existing directories, broken links and links to a different
source are kept and reported. This shares skill files only; it does not copy plugin
hooks, agents, MCP configuration or settings, or apply a group’s plugin switches.
Subfolder configurations cannot be applied to the whole repository through this control.

**Save and enable for new worktrees** stores the selected skill sources as the repository
default. While HUD is running, it checks for new worktrees every 15 seconds and adds only
missing links. Existing worktrees are unchanged when you enable or update the default;
select them for manual application. Each worktree can use the default, be excluded, or
save a separate selection. Disabling automatic application preserves existing links.
Sources are pinned to the paths you selected; moving/deleting a source or replacing a
plugin cache version is reported rather than silently choosing a same-named skill.
Removed worktrees are disabled. Paths under `/Volumes` are left unchecked.

The first agent session may start before the background check finishes. If you need the
files in place before launch, run `agent-hud worktrees apply` inside that checkout,
using the same HUD data directory as the dashboard. It applies the saved default or
custom selection and respects exclusions; it does not start or restart an agent.
`agent-hud worktrees` prints the file states without applying anything.

File states do not prove what an existing session can use. [Codex](https://learn.chatgpt.com/docs/build-skills)
detects skill changes automatically; check `/skills`, and restart only if updates do not
appear. [Claude Code](https://code.claude.com/docs/en/skills#edit-a-skill-during-a-session)
may need `/reload-skills` if the top-level directory did not exist when the session began.
On Claude Code 2.1.277 and later, a worktree without its own `.claude/skills` can read the
main checkout’s skills. Creating that directory stops the fallback, so choose only
`.agents/skills` to share with Codex alone. These session behaviors follow the official
documentation; this feature was tested with temporary Git worktrees and HTTP/browser
requests, not live Codex or Claude sessions.

## Declaring stages

```bash
agent-hud stage set STAGE --task "TASK" [--progress N]
```

An agent runs this to say which stage it is in (for example plan, implement, test or review)
and what it is working on. While it waits on subagents it started, it declares that as a
stage too (for example `wait`), so the wait does not count as time in the previous stage.
The command only checks the values: it prints `stage: STAGE`, or
an error with exit code 2, and stores nothing. The declaration is recorded by the
`PreToolUse` hook that observes the agent's shell commands, for Claude Code and Codex
sessions in a project whose activity observation is connected
([Connection guide](docs/specs/2026-11-30-live-activity.md#connection)). The hook records
only what the command would accept.

Run it as its own command. The hook records it only when the whole shell command is
`agent-hud stage set STAGE --task "TASK"`, optionally followed by `--progress N`. Joined
to another command with `&&`, `;` or a pipe, or written over more than one line, it is not
recorded. As in the shell, an unquoted word that starts with `#` begins a comment and is ignored.

- `STAGE`: one word, 1–20 letters, digits, `-`, `_` or `.`.
- `TASK`: a short title, not a sentence: 1–40 letters, digits, spaces or `-_./:#()·,`,
  with no space at either end, and not ending in `.`, `?`, `!`, `다` or `요`.
- `--progress N`: how far the current stage has come, as a whole number from 0 to 100. Add
  it in a long stage when you know it. Any other value rejects the whole declaration.
  Declaring the same stage and task again does not start a new stage; it only replaces the
  progress with the latest value. A different task starts a new stage, even with the same
  stage name.

The **Worktrees** tab shows the declarations for each session. In the list, the stage column
shows the latest stages as chips (earlier ones fold into `+N`), with the task as the chip's
tooltip and how long the current stage has run. The diagram draws each stage as a bar on the
session's timeline. The time before the first declaration is a dashed bar with no label
and "Before declaring" in its tooltip; a session that has declared nothing shows its state
on that bar instead. Running subagents get their own rows under the session. Ended subagents
fold into one "Ended subagents N" line, in the list and in the diagram; while folded, the
diagram shows each one's run as a translucent box over the parent session's row, and clicking
the box or the line unfolds them. The log below the selected session has a row per stage with
its time, stage, task, what was read, tool calls and subagents. When something was read, run
or started before the first declaration, that stretch is a "Before declaring" row there. Progress fills the current stage's chip in the list and in the log
up to N% and adds `N%` to its tooltip; on the diagram's current bar it appears only in the
tooltip. Past stages show no progress.

Agents are asked to declare stages by hooks: Claude Code's `SessionStart`, `SubagentStart`
and `UserPromptSubmit` hooks and Codex's `SessionStart` and `UserPromptSubmit` hooks add a
fixed request to the agent's context, when observation is on for that agent in the project
and the `agent-hud` command is on the `PATH`.

## Managing the service

For a script install:

```bash
launchctl list | grep agent-hud                               # check it is running
launchctl kickstart -k gui/$(id -u)/com.agent-hud             # restart
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.agent-hud.plist  # stop until next login
tail -f ~/.claude/tools/agent-hud/launchd.err.log             # view logs
```

With Homebrew, use `brew services restart agent-hud` and `brew services stop agent-hud`;
logs are in `$(brew --prefix)/var/log/agent-hud.err.log`. `agent-hud open` opens the
dashboard in your browser, starting it first if it is not running.

If settings for the old `com.agent-hud` service remain after moving to Homebrew, the dashboard shows a warning and the command to stop it. HUD does not stop it on its own.

The dashboard always uses port 41717, so bookmarks and the installed app keep working. If
another program already uses that port, the dashboard waits for it to be free instead of
moving to another number, and says so in the log.

If `CLAUDE_HUD_DISABLE=1` is set before a session's hook runs, that session neither starts
a server nor registers its project, and `groups` and `apply` do nothing. A server that is
already running keeps running.

## Open it as an app

Click **Install app** in the top bar to get a window without browser chrome and with its
own icon. Chrome and Edge install it in one step. In other browsers,
including Safari, it tells you which menu to use instead (Safari on macOS Sonoma or later: File → Add to Dock).

## Updating

Once a day the dashboard checks GitHub Releases for a new version and shows a notice at
the top of the page when there is one.

- **Homebrew:** click **Update now** in the notice. The dashboard runs `brew update` and
  `brew upgrade agent-hud`, restarts itself on the new code, and the page reloads. From a
  terminal: `brew update && brew upgrade agent-hud && brew services restart agent-hud`.
- **Cloned:** click **Copy a request for your AI agent** and paste it into your agent, or
  run `git pull` in the clone and then `./install.sh`. The service runs the copy in
  `~/.claude/tools/agent-hud/`, so `git pull` alone changes nothing; `./install.sh` copies
  the new file and restarts the service.

The daily check is the only request the dashboard makes on its own. It downloads an update only when you click **Update now**, and Homebrew does the download. Agent HUD reads and
writes settings files on this computer only and needs no account.

## Known limitations

What works and what does not for each agent, and the rules for agents operating HUD, are in [docs/GUIDE.md](docs/GUIDE.md).

- **macOS only.** The installer and app are built for macOS. On Linux, run `server.py`
  directly and configure a service manager such as `systemd --user` separately.
  macOS features such as the Finder folder picker are unavailable. On Linux, if a
  project's `.git` folder is deleted and re-created at the same path, Agent HUD may not
  notice it is a new checkout (Linux does not report folder creation time and often
  reuses the same inode), so it will not offer the recovery prompt for that project;
  files are not changed. Windows is not
  supported yet ([#1](../../issues/1)).
- **Plugin changes take effect from the next session.** Claude Code reads plugin state
  when a session starts.
- **You can't hide one skill of a plugin.** A `permissions.deny` entry stops the skill
  from being invoked, but its name and description still load every session, so it
  saves no tokens ([docs/ADR.md](docs/ADR.md) section 10). Turning the whole plugin off
  is the only way.

## Feedback and contributing

Report bugs and suggestions in [Issues](../../issues), in English or Korean. The "send
feedback ↗" link at the bottom of the dashboard opens an issue form with the version
already filled in. To run it from a checkout, run the checks, or add a panel, see
[CONTRIBUTING.md](CONTRIBUTING.md). Design decisions and the alternatives behind them
are in [docs/ADR.md](docs/ADR.md).

## License

MIT. See [LICENSE](LICENSE).
