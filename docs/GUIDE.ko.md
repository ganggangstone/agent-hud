# Agent HUD에서 되는 것과 안 되는 것

Agent HUD를 쓰는 사람과, 사람 대신 HUD를 다루는 에이전트를 위한 문서입니다.

근거 표시: **[실측]** 직접 실행, **[문서]** 공식 문서, **[미확인]** 확인하지 못함.

## 먼저 알아 둘 것

스킬과 플러그인 스위치는 Claude Code에 적용됩니다. 그룹은 스킬 링크와 지침을 적용하고, 미리보기와 승인 뒤 Codex와 Antigravity의 프로젝트 설정도 쓸 수 있습니다.

- **스위치**(항상, /이름 칠 때만 사용, 제외)는 Claude Code의 `skillOverrides`만 씁니다.
- **그룹**은 Claude Code의 플러그인과 스킬을 켜고 끄고, 스킬 링크를 `.claude/skills`와 `.agents/skills`에 놓고 선택한 마크다운 작업 지침을 적용합니다.
- **머리글의 수**는 HUD의 계산값입니다. 세션에서 실제로 올라간 양을 잰 값이 아닙니다.
- 스위치와 플러그인 변경은 **다음 세션부터** 적용됩니다.

## 에이전트별 표

| 에이전트 | HUD로 스킬 끄기 | 그룹 링크로 스킬 추가 | 지침 집계 |
|---|---|---|---|
| Claude Code | 됨 [실측] | 됨 [실측] | 됨. 상위 폴더, `.claude/CLAUDE.md`, 규칙, `AGENTS.md` 대체, `claudeMdExcludes`, `@` 가져오기 반영 [실측] |
| Codex | 승인 뒤 그룹에 필요 없는 내장 전체와 확인된 로컬 플러그인은 프로젝트 `.codex/config.toml`로 조정. 개별 스킬은 실행 인자 `-p`/`-c` 필요 [실측, 0.177.4] | 됨 (`.agents/skills`) [문서] | 됨. Git 루트부터 폴더마다, 대체 파일 이름과 크기 한도 반영 [실측]. 빈 `AGENTS.override.md`는 같은 폴더의 `AGENTS.md`를 막음 [실측] |
| Antigravity | 그룹 밖 스킬에 한해 미리보기와 승인 뒤 프로젝트 `.agents/skills.json`에 제외 이름을 씀. 추적 파일은 파일별 승인 [agy 1.5.32·1.6.0 ACP 실측] | 됨 (`.agents/skills`) [문서]. 다만 작업 폴더 밖을 가리키는 링크는 `agy --add-dir <링크 대상의 부모 폴더>`로 띄워야 읽음. HUD가 복사할 명령을 보여 줌 [실측: `agy acp`, 대화형 화면 미확인] | 됨. 시작 폴더의 지침과 `always_on` 규칙 [실측], 전역 지침과 규칙 [문서] |
| Cursor | 안 됨 | 됨. 다만 전역 폴더도 읽어 프로젝트별로 나눌 수 없음 [문서] | 부분. 루트 `AGENTS.md`만 셈 [미확인: 규칙 파일 집계, [#35](../../../issues/35)] |
| Copilot | 안 됨 | 됨. 다만 전역 폴더도 읽어 프로젝트별로 나눌 수 없음 [문서] | 부분. `.github/copilot-instructions.md`와 루트 `AGENTS.md`만 셈 [미확인: [#35](../../../issues/35)] |

**관련 문서:** 지침 파일 본문에 경로나 링크로 적힌 문서는 지침 탭의 그 파일 아래에 표시합니다. 필요할 때 읽히는 문서라 시작 합계에는 없습니다. 글자에서 자동으로 찾은 것이라 틀릴 수 있고, 지침 파일의 폴더와 프로젝트 안의 `.md`, `.mdc`, `.txt`만 표시합니다.

Codex는 신뢰한 프로젝트에서만 프로젝트 설정을 적용합니다. 추적 파일은 파일별 승인이 필요하고 해제하면 HUD가 쓴 값만 되돌립니다. 사용자 설정에서 꺼 둔 플러그인은 미리보기에서 해당 항목을 명시적으로 켜지 않으면 꺼진 상태를 보호합니다. 원격 플러그인과 플러그인의 앱·MCP 효과는 확인하지 않았습니다.

파일별 승인은 현재 계획이 미리보기 지문과 같은지 확인하며, 사람이 승인했다는 증거는 아닙니다. 팀이 커밋하는 파일은 승인 창에서 파일마다 체크하고, 변경은 Git diff에 나타납니다. AI에게 맡길 때는 AI가 대신 승인할 수 있음을 알고 사람이 diff를 확인하세요.

승인 값이 없는 `/api/activate`, `agent-hud apply`, MCP는 Claude 그룹을 적용할 수 있지만 agy·Codex 설정은 계획만 반환하고 `.agents/skills.json`, `.agents/plugins.json`, `.codex/config.toml`에 쓰지 않습니다. 15초 워크트리 루프도 이 설정은 쓰지 않으며 스킬 링크를 적용하고 agy·Codex 계획을 반환하지 않습니다. HUD는 HTTP의 `agy_approval`(여러 워크트리는 `agy_approvals`)로 승인 값을 보내고, CLI는 `--agy-fingerprint`와 `--approve-agy-files`, 또는 워크트리별 `--repo --agy-approvals-json`을 받습니다. 유효한 호스트로 보낸 로컬 요청은 `Origin` 헤더가 없어도 허용됩니다. 같은 컴퓨터의 프로그램이나 AI는 이 값을 얻어 보낼 수 있고 파일을 직접 고칠 수도 있으므로, 이 승인은 HUD의 의도하지 않은 쓰기를 막는 장치이지 로컬 프로세스를 막는 보안 경계가 아닙니다.

사용자 설정에서 꺼 둔 플러그인을 켤 때 일반 단일 프로젝트 CLI에는 `codex_enable` 옵션이 없습니다. HUD 화면의 항목별 체크를 사용할 수 있고, HTTP 승인 값이나 CLI의 `--repo --agy-approvals-json`에도 `codex_enable`을 담을 수 있습니다. MCP에는 승인 인자가 없습니다.

agy 플러그인을 명시적으로 선택하면 HUD가 승인 뒤 `.agents/plugins.json`에 제외 이름을 쓰고 해제 때 HUD 항목만 되돌린다. 스킬 이름 제외로 CLI 전역 스킬과 플러그인 속 개별 스킬은 숨길 수 없다. `entries`·`inherits`의 추가 플러그인 경로가 있으면 플러그인 쓰기를 막으며 대화형 TUI는 확인하지 않았다.

**Gemini CLI:** v0.6.4부터 HUD에 별도 행이 없습니다. 무료 등급과 Google One은 2026년 6월 Antigravity CLI로 교체됐습니다. `GEMINI.md`는 Antigravity 파일로 표시하고, `.gemini/skills`와 Gemini CLI 설정은 읽지 않습니다.

## 자주 틀리는 것

| 하려는 일 | 결과 | 대신 할 일 |
|---|---|---|
| 스위치로 Codex 스킬 끄기 | 안 꺼짐: 개별 스킬 스위치는 Claude Code 설정만 씀 | Codex의 실행 인자(`-p`/`-c`, 프로젝트 `config.toml`은 `skills.config`를 무시함)를 직접 쓰거나, 프로젝트 링크를 뺌 |
| `claudeMdExcludes`로 Codex 지침 끄기 | Codex는 이 설정을 읽지 않음 | Codex의 파일 구조로 조정 |
| 플러그인 안의 스킬 하나만 끄기 | 안 됨. `permissions.deny`도 토큰을 못 줄임 [실측] | 플러그인을 통째로 끔 |
| 폴더째 링크한 `.agents/skills`에서 "다른 에이전트도 쓰게" 체크 | 쓰기가 막힘 (안전장치) [실측] | 실제 폴더를 두고 스킬별 링크를 사용 |
| 같은 이름의 다른 스킬을 `.claude`와 `.agents`에 두기 | 행이 나뉘어 표시되지만 도구마다 다른 내용을 읽음 | 이름을 다르게 둠 |
| 전역 스킬과 같은 이름의 프로젝트 스킬 만들기 | Claude Code는 전역 스킬을 먼저 씀 [문서] | 이름을 다르게 둠 |

## 에이전트용 안내

HUD 서버는 `http://127.0.0.1:41717`입니다. 없는 경우 임의로 띄우지 말고 사용자에게 알립니다.

**읽기만 하는 것**

```bash
curl -s "http://127.0.0.1:41717/api/state?project=<절대 경로>"   # 패널 전체를 JSON으로
agent-hud groups                                                  # 그룹 목록
agent-hud worktrees [폴더]                                         # worktree의 스킬 상태
agent-hud --help                                                  # 사용법
agent-hud --version                                               # 버전
```

**파일을 바꾸는 것: 사용자가 요청했을 때만**

```bash
agent-hud groups save <이름> [폴더] # 현재 스킬과 플러그인 스위치를 새 그룹으로 저장
agent-hud apply <이름> [폴더]   # 작업 지침, 스킬 링크, Claude Code 설정을 적용
agent-hud apply --off [폴더]     # 관리한 지침과 링크를 지우고 설정을 되돌림
agent-hud apply <이름|--off> --repo [폴더] # 저장소의 현재 워크트리에 적용하거나 해제
agent-hud worktrees apply [폴더]  # 저장된 스킬 구성을 추가
```

저장소 단위 적용은 체크아웃 루트에서 시작하며 실패한 워크트리를 각각 표시합니다. 이후에 새 체크아웃을 만들면 명령을 다시 실행해 포함할 수 있습니다.

**하지 말 것**

- 인자 없는 `agent-hud`는 서버를 띄우는 명령이라 확인용으로 실행하지 않습니다. 포그라운드에서 끝나지 않습니다.
- `POST /api/*`로 설정을 바꾸지 않습니다. 화면을 위한 내부 경로이며, 바뀔 수 있습니다.
- 값을 고치려고 `modes.json`이나 `settings.local.json`을 먼저 건드리지 않습니다. 위 명령이 있으면 그 명령을 씁니다.
- 임시 시험에는 실제 데이터 폴더를 쓰지 않습니다. `AGENT_HUD_HOME`과 `AGENT_HUD_PORT`로 분리합니다.

**바꾼 뒤 확인**

1. `/api/state`로 해당 프로젝트의 값을 다시 읽습니다.
2. 스위치와 플러그인 변경은 새 세션을 시작해야 적용된다고 사용자에게 알립니다.
3. 실제 적용 여부가 중요하면 Claude Code 안에서 `/context`로 확인합니다.

### 에이전트에게 붙여 넣는 문장

꺾쇠 안을 실제 폴더나 스킬 이름으로 바꿔 보냅니다.

**한 프로젝트에서 Codex와 Claude Code의 지침·스킬 공유.** HUD를 설치한 뒤 기존 프로젝트의 두 에이전트 설정을 맞추고 싶을 때 씁니다.

```text
<프로젝트 절대 경로>에서 Codex와 Claude Code가 읽는 지침과 <공유할 스킬 이름들>의 실제 원본을 확인해줘. 공통 지침은 루트 AGENTS.md에 두고, 루트 CLAUDE.md에서 @AGENTS.md로 불러오는 변경안을 보여줘. 기존 지침과 Claude 전용 문구를 보존하고, AGENTS.override.md나 제외 설정, 같은 이름의 다른 스킬이 있으면 알려줘. 선택한 스킬은 참고 파일을 포함한 원본 폴더 하나를 두고 HUD에서 .agents/skills와 .claude/skills에 개별 링크로 연결할 방법을 보여줘. 전역 설정은 그대로 두고, 파일을 바꾸기 전에 확인받아. 적용 후에는 새 세션에서 양쪽이 실제로 읽는 지침과 스킬을 확인해줘.
```

**Claude Code 세션 시작 때 스킬 본문 읽기.** 한 프로젝트의 새 세션마다 스킬 본문이 필요할 때 씁니다.

```text
<프로젝트 절대 경로>의 .claude/settings.local.json에 Claude Code SessionStart 훅을 추가해, 세션을 열 때 <프로젝트 기준 SKILL.md 경로>의 본문을 출력해줘. 기존 훅을 보존하고 전역 설정에는 쓰지 마.
```

바뀌는 파일은 `<프로젝트>/.claude/settings.local.json`입니다.

**Codex에서 스킬을 계속 제외할 설정 준비.** 여러 프로젝트에 걸쳐 같은 스킬을 제외할 때 씁니다.

```text
<정확한 스킬 이름 또는 SKILL.md 절대 경로>를 Codex의 모든 프로젝트에서 제외하는 skills.config 항목을 보여주고, 어느 config.toml에 넣을지 알려줘. 기존 규칙의 순서를 보존하고 전역 설정은 내가 승인한 뒤에 저장해줘.
```

승인 뒤 바뀌는 파일은 `$CODEX_HOME/config.toml`입니다. `CODEX_HOME`이 없으면 `~/.codex/config.toml`을 씁니다.

## MCP로 에이전트 연결

MCP는 선택 기능입니다. 아래 명령으로 SDK를 전용 파이썬 환경에 설치합니다. 에이전트와 대시보드가 같은 버전과 데이터를 쓰도록 대시보드의 `server.py`와 데이터 폴더를 사용합니다.

MCP는 agy와 Codex 변경 미리보기를 반환하지만 해당 설정을 승인하거나 쓰지 않습니다. 사용자는 HUD 화면이나 CLI에서 변경을 확인하고 승인할 수 있습니다. 사용자 설정에서 꺼 둔 플러그인은 HUD 체크박스로 켤 수 있으며, 위에서 설명한 HTTP와 `--repo --agy-approvals-json`으로도 선택을 보낼 수 있습니다.

```bash
python3 -m venv ~/.agent-hud-mcp
~/.agent-hud-mcp/bin/python -m pip install 'mcp>=1.28,<2'
```

MCP 클라이언트에 `agent-hud`라는 stdio 서버를 추가합니다. 아래는 `install.sh`로 설치했을 때의 실행 파일과 인자입니다. 클라이언트 설정에는 절대 경로를 적습니다.

```text
command = /Users/your-name/.agent-hud-mcp/bin/python
args = ["/Users/your-name/.claude/tools/agent-hud/server.py", "mcp"]
```

기본 데이터 폴더는 `server.py`가 있는 곳입니다. 설치 방식에 따라 경로가 다르면 MCP 서버의 환경 변수 `AGENT_HUD_HOME`에 대시보드의 데이터 폴더를 지정합니다. 경로는 [데이터 위치 안내](../CONTRIBUTING.md#where-its-data-lives)에서 확인할 수 있습니다.

- `list_task_groups()`로 그룹 목록을 봅니다.
- `get_task_group(name)`으로 저장된 지침, 구성원, 스킬 원본 경로를 봅니다.
- `create_task_group(name, instructions="")`으로 새 이름의 그룹을 만듭니다. 마크다운 지침은 선택 사항입니다.
- `edit_task_group(name, action, ...)`으로 기존 정의를 편집합니다. `action="instructions"`일 때 `instructions`에 마크다운을 넣습니다. 지우려면 빈 문자열을 넣습니다. `add`, `remove`, `exclude`에는 구성원 이름인 `member`와 종류인 `kind`(`skill` 또는 `plugin`)를 넣습니다. `exclude`는 구성원을 정의에 남겨 두되 적용할 때는 뺍니다. 스킬 추가 시 알려진 원본 경로를 `source`로 지정할 수 있습니다. `manual` 또는 `always`와 스킬 이름인 `member`를 전달하면 호출 방식을 바꾸며, 제외한 스킬은 다시 들어옵니다(제외한 플러그인은 `kind="plugin"`으로 `always`를 전달합니다). 담긴 플러그인 속 스킬 하나는 `plugin`(`이름@마켓`)과 스킬 폴더 이름인 `member`를 `manual`, `always`, `exclude`와 함께 전달합니다.
- `get_active_task_group(project)`로 프로젝트 배정, 지침 상태, 최근 적용 결과를 확인합니다.
- `set_active_task_group(project, task_group)`은 사용자가 요청한 그룹을 적용합니다. 적용을 풀 때는 `task_group`에 JSON `null`을 넣습니다.

그룹 생성과 편집은 사용자가 요청할 때 실행합니다. 그룹 정의는 프로젝트들이 공유합니다. 각 프로젝트에는 다음에 적용할 때 저장한 내용이 반영됩니다.

`project`에는 Agent HUD에 등록된 프로젝트의 절대 경로를 넣습니다. Codex에서 도구 실행 확인이 뜨면 대상 프로젝트와 그룹을 확인한 뒤 승인합니다. 실제 지침과 스킬은 새 세션을 열어 확인합니다.

## 업데이트

```bash
brew update && brew upgrade agent-hud && brew services restart agent-hud
```

`brew update`를 빼면 tap이 옛 상태로 남아 새 버전을 찾지 못합니다 [실측]. 업데이트 알림은 하루 한 번 확인하므로 릴리스 직후에는 늦게 보일 수 있습니다.

## 확인되지 않은 것

아직 측정이 필요한 동작은 [#35](../../../issues/35)에 모아 둡니다. 이 문서의 내용이 실제 동작과 다르면 이슈로 알려 주세요.
