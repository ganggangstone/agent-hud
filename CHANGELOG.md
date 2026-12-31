# 바뀐 것 / Changelog

각 항목은 한국어 먼저, 영어 다음. Each entry is Korean first, then English.

## v0.9.2

- 데모 GIF를 세션 20개의 단계를 보는 워크트리 화면과 스킬 공유·작업 그룹 적용 장면으로 바꾼다. README와 웹사이트 첫머리는 세션 단계 보기를 먼저 소개하고 소개 영상 링크를 단다.
- 처음 시작 안내와 `agent-hud` 명령 도움말에 남아 있던 옛 탭 이름 「라이브 현황」을 지금 이름 「개요」로 고친다.
- 웹사이트 첫 화면이 좁은 화면과 넓은 화면 모두에서 아래 내용과 같은 좌우 여백을 쓴다.

- The demo GIF now shows the Worktrees tab with 20 sessions and their stages, then sharing a skill and applying a Task Group. The README and website intro lead with session stages and link the introduction videos.
- The getting-started steps and the Korean `agent-hud` command help now use the current tab name, Overview, instead of the old "live activity" wording.
- The website hero uses the same side padding as the rest of the page on narrow and wide screens.

## v0.9.1

- 작업 그룹 메뉴의 안내 문구가 한 단어만 따로 남은 채 줄바꿈되지 않게 한다.
- Linux에서 프로젝트의 `.git` 폴더를 지우고 같은 경로에 다시 만들면 복구 안내가 나오지 않을 수 있음을 README에 적는다.

- The Task Group menu hint no longer wraps with a single word left on its own line.
- The README notes that on Linux, re-creating a project's `.git` folder at the same path may not show the recovery prompt.

## v0.9.0

- 작업 그룹에 플러그인과 스킬을 검색해 여러 개 함께 추가한다. 같은 이름의 다른 파일을 고르고, 다른 그룹에 들어 있는 항목과 이미 추가한 항목을 확인할 수 있다.
- 추가 창에 이 프로젝트에서 최근 24시간 동안 Claude Code가 사용한 스킬을 최대 5개 추천한다. 선택한 항목이 검색 결과에서 가려져도 다시 볼 수 있다.
- 저장소의 새 워크트리에 작업 그룹을 자동 적용하도록 설정하고, 워크트리별 적용 결과와 오류를 확인한다.
- 사이드바에서 같은 저장소의 프로젝트와 워크트리를 묶고, 이름이 같은 폴더에는 상위 폴더를 함께 표시한다.
- 처음 시작 안내를 개요 탭에 간결하게 표시하고, 지금 필요한 단계와 연결 명령을 보여 준다.
- 설정 탭에 에이전트의 연결, 활동 기록, 단계 알림 상태와 필요한 조치를 표시한다.
- `install.sh`로 설치할 때 `~/.local/bin/agent-hud` 명령을 만들고, PATH 설정이 필요하면 안내한다. 기존의 다른 파일은 덮어쓰지 않는다.
- Antigravity의 전역 연결 설정도 인식한다. Codex 연결은 승인 상태를 `/hooks`에서 확인하도록 안내한다.
- 상태 조회의 반복 계산과 워크트리 Git 호출을 줄이고, 그룹을 저장하는 동안에도 화면 상태를 읽을 수 있게 한다.
- 화면 갱신이 반복해서 실패하면 연결 상태를 알리고, 요청이 오래 걸리거나 실패한 경우 안내를 표시한다.
- 손상된 데이터 파일을 발견하면 변경 전에 알리고 덮어쓰기를 막는다. 형식이 잘못된 Claude 설정도 보호한다.
- 작업 그룹과 에이전트 연결 설명을 정리하고, 한국어 화면과 문서에서 작업 그룹이라는 이름을 일관되게 쓴다.
- 스킬 공유 설정의 목록과 설정 탭을 정돈하고, 긴 스킬 설명은 한 줄로 줄여 전체 설명을 확인할 수 있게 한다.
- 링크의 색과 키보드 초점 표시를 테마에 맞추고, 세션 시작 시 읽는 양에서 같은 상태의 반복을 줄인다.

- Search for and add multiple plugins and skills to a Task Group. Choose between different files with the same name and see items already in this or another group.
- The add dialog recommends up to five skills used by Claude Code in this project in the past 24 hours. Selected items remain accessible when a search hides them.
- Enable automatic Task Group application for new worktrees in a repository and inspect results and errors for each worktree.
- The sidebar groups projects and worktrees by repository and shows the parent folder when names collide.
- A compact Getting started guide appears on Overview with the current step and connection commands.
- Settings shows each agent's connection, activity recording, and stage reminder status with any needed action.
- Installing with `install.sh` creates the `~/.local/bin/agent-hud` command and explains PATH setup when needed. It does not overwrite another existing file.
- Antigravity global connection settings are recognized. Codex users are directed to `/hooks` to check approval status.
- State requests reuse repeated calculations and make fewer worktree Git calls; the dashboard can read state while a group is being saved.
- A banner reports repeated refresh failures, and the page reports requests that time out or fail.
- Damaged data files are reported before changes and protected from overwriting. Malformed Claude settings are protected too.
- Task Group and agent connection explanations are streamlined, with consistent Task Group terminology in Korean.
- Skill sharing and Settings are organized for easier scanning; long skill descriptions are shortened to one line with the full text available.
- Link colors and keyboard focus match the theme, and identical session-start reading statuses are grouped together.

## v0.8.0

- 상단 탭 줄을 키운다(높이 38px, 글자 15px, 좌우 여백 20px, 선택 안 된 탭 글자는 더 진하게). 스킬 표의 「공유」 열 제목을 「다른 에이전트도 쓰기」로 바꾸고, 열 제목과 「Codex 플러그인 스킬」 묶음 행에 마우스·키보드로 여는 ? 말풍선을 둔다. 읽는 에이전트 열은 줄바꿈 없이 한 줄로 두고 열 너비를 다듬으며, 지침 탭의 「읽는 순서」 띠는 글자 중간에서 끊기지 않게 한다.
- 그룹이 없을 때 빈 화면 문구와 화면 안내문에 남아 있던 옛 이름(Task Group)을 「그룹」으로 고치고, 첫 상태 응답이 오기 전에는 본문과 사이드바에 「불러오는 중…」을 보인다.
- 개요 탭 다듬기: 바깥 카드를 없애 제목·타일·상자가 본문 위에 바로 놓이게 하고, 경로는 한 줄로 줄이며 브랜치는 별도 칩으로 뒤에 둔다. 없는 지침 파일은 이름 3개까지만 보이고 나머지는 「외 N개」로 줄인다. 그룹 탭 카드는 이 폴더에 적용한 그룹, 방금 저장한 그룹, 나머지 순으로 놓는다. 한국어 소개 페이지의 옛 이름(Task Group, 에이전트 지침 탭)도 고친다.
- 개요 탭을 숫자 타일 4개(적용 그룹·세션 시작 때 읽는 양·항상 켜진 스킬·지침 파일), 「지금 이 폴더의 에이전트」 행(작업 중·대기·연결 안 됨 칩과 연결 단추), 「이 폴더에서 정리할 것」 상자(없는 지침 파일·끌 수 없는 Codex 플러그인 스킬·스킬 링크 상태)로 바꾼다. 머리 줄에는 경로·브랜치와 「워크트리 N곳에 적용」 단추를 두고, 옛 그룹 상태 단추는 없앤다. (#55)
- README와 가이드의 옛 탭·버튼 이름(Task Group, 플러그인 & 스킬, 에이전트 지침, Activity)을 지금 이름(그룹, 스킬, 지침, 개요)으로 고친다.
- 그룹 탭을 2열 카드 격자(900px 아래는 1열)로 바꾼다. 카드마다 이름·상태 알약(적용 중·정의 바뀜·방금 저장됨 등)과 지침 편집·적용(해제)·「워크트리 N곳에 ▾」 메뉴를 두고, 적용 중인 카드만 강조 테두리를 쓴다. 적용된 카드에는 디스크 상태 한 줄(에이전트별 구성원 수·지침, 다시 적용, 확인 요청문·Codex 실행 명령 복사)이 붙고, 구성원 행에서 항상/이름 칠 때만을 고르고 출처를 비교하거나 뺄 수 있다. 머리 줄과 마지막 점선 카드의 「지금 상태로 저장」은 스킬 탭의 저장 폼을 바로 연다. (#54)
- 지침 탭을 고정 열 표(파일·읽는 에이전트·상태·크기·수정)로 바꾼다. 전역·프로젝트·하위 에이전트 묶음 행과 개수가 있는 필터 칩, 읽는 순서 안내 띠를 두고, @로 끌어온 문서는 들여쓰고 관련 문서가 4개 이상이면 한 줄로 접는다. 없는 파일은 「없음」 행과 만드는 방법 안내로 보이고, 요청 복사 버튼은 상단 막대에만 둔다. 스킬 표의 읽는 에이전트 열, 상단 막대, 사이드바 요약 카드는 1280px에서 한 줄에 들게 줄인다. (#53)
- 스킬 탭을 고정 열 표(이름·토큰·읽는 에이전트·상태·공유)로 바꾼다. 필터 칩에 개수를 보이고, 플러그인·개별 스킬·Codex 플러그인 스킬을 묶음 행으로 나눈다. 상태는 세그먼트를 눌러 바로 정하고, 공유는 토글로 바꾼다. Codex 전역 스킬 행에는 점선 표시를 둔다. 탭 순서는 개요·스킬·지침·그룹이고, 그룹이 없는 폴더는 사이드바 이름 옆을 비운다. (#52, #47)
- 사이드바를 232px 전체 높이로 바꾸고, 항목 오른쪽에 적용 그룹명과 「전체」 옆에 프로젝트 수를 보이며, 하단에 세션 시작 시 읽는 양 카드를 둔다. 본문 위에는 프로젝트·적용 그룹 경로와 탭, 요청 복사·설치·언어·테마 막대를 둔다. 머리글의 토큰 표는 없앤다. (#56)
- 탭 이름을 스킬·지침·그룹으로 줄이고, 스위치 칩은 항상·이름 칠 때만·제외로 바꾼다. 요청 복사와 그룹 저장 버튼 문구, 머리말 제목도 짧게 고친다. (#51)
- 글자 크기를 다섯 단계로 줄이고, 2차 버튼과 다크 테두리, 행 구분선 색을 정리한다. (#50)
- 탭을 누르면 서버 응답을 기다리지 않고 그 탭 본문을 바로 그린다. 스킬 공유 설정은 스킬 탭에서 열린다. (#49)

- The Overview tab shows four stat tiles (applied group, read at session start, always-on skills, instruction files), an "agents in this folder" box (working / idle / not connected chips with connect buttons) and a "to tidy in this folder" box (missing instruction files, Codex plugin skills that cannot be switched here, skill link state). The title row has the path, branch and an "apply to N worktrees" button; the old group-state button is gone. (#55)
- README and guides use the current tab and button names (Groups, Skills, Instructions, Overview) instead of Task Group, Plugins & skills, Agent instructions and Activity.
- The Groups tab is a two-column card grid (one column under 900px). Each card has the name, a status pill (applied, definition changed, just saved, ...) and Edit instructions / Apply (Clear) / an "N worktrees" menu; only the applied card gets the accent border. An applied card carries a one-line disk status (per-agent member counts and instructions, Apply again, copy check request / Codex command), and member rows pick Always / By name, compare sources or remove. The header button and the dashed last card open the save form on the Skills tab. (#54)
- The Instructions tab is a fixed-column table (file, read by, state, size, modified) with Global / Project / Subagents group rows, filter chips with counts and a reading-order strip. Pulled-in documents are indented, and more than three related documents fold into one row. Missing files show a Missing row with a how-to hint, and the copy-request button lives only in the top bar. The Skills table agent column, the top bar and the sidebar summary card now fit one line at 1280px. (#53)
- Sidebar is 232px full height with the applied group name on each item and the project count beside All, plus a session-start summary card at the bottom. A top bar above the body holds the project / applied-group breadcrumb, tabs, copy-request, install, language and theme controls. The header token table is removed. (#56)
- Shorter tab names (Skills, Instructions, Groups) and switch chips (Always, By name, Off); shorter copy-request, save-group and headline labels. (#51)
- Type scale reduced to five sizes; secondary buttons, the dark border and row dividers get their own tokens. (#50)
- The Skills tab is a fixed-column table (name, tokens, agents, state, share) with filter chips that show counts and group rows for plugins, standalone skills and Codex plugin skills. State is set by clicking a segment and sharing by a toggle. Codex global skill rows get a dashed marker. Tabs run Overview, Skills, Instructions, Groups, and a folder with no group leaves its sidebar group slot empty. (#52, #47)
- Clicking a tab draws that tab's body at once instead of waiting for the server response. Opening skill sharing setup goes to the Skills tab. (#49)

## v0.7.1

- 스킬 원본과 충돌을 확인하고, 필요한 프로젝트 스킬과 선택 지침을 골라 Task Group으로 저장한다.
- 그룹 적용 결과에서 에이전트별로 찾은 스킬과 지침을 확인하고, 빠진 Claude Code 링크나 원본 비교로 바로 이동한다.
- 저장한 그룹이 마지막 적용과 다르면 확인 후 재적용할 수 있다. 파일과 설정이 맞으면 새 세션 확인 요청을 복사할 수 있다.

- Review skill sources and conflicts, then save selected project skills and optional instructions as a Task Group.
- Compare the skills and instructions found for each agent, and jump to missing Claude Code links or conflicting sources.
- Reapply a changed Task Group after confirming it. When files and settings match, copy a request to verify them in fresh sessions.

## v0.7.0

- **Task Group.** 프로젝트에서 작업 지침, 스킬, 플러그인을 함께 전환한다. 해제하면 그룹이 바꾼 설정을 복원한다.
- 스킬의 수동 호출 상태를 저장하고, 현재 스위치로 새 Task Group을 만들거나 같은 저장소의 워크트리에 일괄 적용할 수 있다. (#44, #45, #46)
- MCP로 Task Group을 조회·생성·편집하고 프로젝트에 적용하거나 해제할 수 있다.
- 기본 화면에서 Codex·Claude Code 공유 설정 요청을 복사할 수 있다. 화면 문구를 정리하고 활성 그룹에는 해제 버튼을 표시한다. (#47, #48)

- **Task Groups.** Switch project instructions, skills, and plugins together. Clearing a group restores the settings it changed.
- Save manual skill invocation, capture the current switches as a Task Group, and apply groups across repository worktrees. (#44, #45, #46)
- Use MCP to inspect, create, edit, apply, and clear Task Groups.
- Copy a Codex and Claude Code setup request from the default tab. The dashboard uses shorter copy and shows a Clear button on active groups. (#47, #48)

## v0.6.8

**Codex 스킬 수가 실제와 맞는다.** Codex 플러그인과 내장 스킬을 Codex 집계에 넣었다. 플러그인 스킬은 `플러그인:이름`으로 표시한다.
`allow_implicit_invocation: false`인 스킬과 플러그인의 이전 버전은 Codex 목록에 없으므로 세지 않는다. (#43)

**The Codex skill count matches Codex.** Codex plugins and built-in skills are now counted, and plugin skills show as `plugin:name`.
Skills with `allow_implicit_invocation: false` and older plugin versions aren't in Codex's list, so they aren't counted. (#43)

## v0.6.7

**그룹을 Codex에서도 쓸 수 있다.** Codex 0.166은 프로젝트 설정으로 전역 스킬을 끄지 못한다. 적용한 그룹 아래에 그룹 밖 스킬을 그 실행에서만
끄는 `codex -c ...` 명령을 복사하는 버튼을 넣었다. Codex 플러그인과 내장 스킬도 함께 끈다. 그냥 `codex`를 실행하면 다시 읽고, 스킬이
늘면 명령을 다시 복사해야 한다. (#42)

**Groups now work in Codex.** Codex 0.166 can't disable global skills from project config. An applied group now has a button that
copies a `codex -c ...` command hiding skills outside the group for that run only, including Codex plugins and built-ins. Plain
`codex` still reads them, and you need to copy the command again when skills are added. (#42)

## v0.6.6

**꺼진 플러그인의 스킬을 링크해도 Claude Code 집계가 맞다.** Claude Code는 `.claude/skills`의 링크를 플러그인과 별개로 읽는다.
이 링크를 별도 행과 스위치로 보여 주고 측정대로 센다. 플러그인 스킬의 공유 체크박스는 `.agents/skills`에만 걸고, `.claude/skills`만
관리하는 프로젝트에서는 플러그인 스킬의 공유를 막는다. (#40)

**Claude Code를 나중에 설치하면 빠진 링크를 알려 준다.** `~/.claude` 없이 공유했던 프로젝트에 `.claude/skills` 링크가 없거나 끊어져
있으면 안내하고, 누를 때만 연결한다. 프로젝트별 공유 폴더 설정을 읽고 쓰는 동안 잠가 고른 값을 잃지 않는다. (#41)

**The Claude Code count is right for linked skills of a disabled plugin.** Claude Code reads links in `.claude/skills` separately
from the plugin. They now get their own row and switch and are counted as measured. The share checkbox for a plugin skill only
uses `.agents/skills`, and sharing a plugin skill is blocked in projects that manage only `.claude/skills`. (#40)

**Installing Claude Code later tells you which links are missing.** If a project shared without `~/.claude` has missing or broken
`.claude/skills` links, the HUD says so and connects them only when you click. Per-project share folder settings are locked while
being read and written, so a choice isn't lost. (#41)

## v0.6.5

**Claude Code 없이도 그룹과 공유가 동작한다.** 플러그인이 없어도 스킬로 그룹을 만들 수 있고, 바꿀 값이 없으면
`.claude/settings.local.json`을 만들지 않는다. 플러그인·스킬 탭에서 프로젝트마다 공유 폴더(`.claude/skills`, `.agents/skills`)를
고른다. 고르지 않으면 `~/.claude`가 있을 때만 `.claude/skills`를 쓴다. 관리하지 않는 폴더에는 링크와 Claude 설정을 쓰지 않고
공유 판정에서도 뺀다.

**그룹이 다른 에이전트에서 하는 일을 보여준다.** 그룹은 Claude Code에서만 나머지를 끈다. 적용한 그룹 아래에 다른 에이전트가
계속 읽는 스킬을 표시한다.

**같은 이름 스킬을 측정한 동작대로 보여준다.** Codex 0.166은 내용이 다른 같은 이름 스킬을 모두 읽고, Antigravity는 프로젝트 쪽만
읽는다. Claude Code는 플러그인 스킬과 이름만 같은 스킬을 별개로 읽으므로 별도 행과 스위치로 표시한다. 내용까지 같은 복사본과
링크는 플러그인 행에 합친다. 겹친 이름에 뜨던 거짓 이름 불일치 경고도 없앴다.

**그룹이 원본 파일을 기억한다.** 이름이 같고 내용이 다르면 파일을 골라 넣는다. 끊어진 링크는 다음 그룹의 원본으로 바꾼다. 링크를 못
지웠거나 다른 폴더가 자리에 있으면 지우지 않고 일부만 적용됐다고 알린다.

**링크로 묶인 스킬 폴더를 인식한다.** `.agents/skills`가 `.claude/skills`를 가리키는 프로젝트는 공유 체크박스가 꺼져 보이고 켜기가
막혔다. 프로젝트 밖이나 다른 폴더로 가는 링크는 계속 막는다.

**Works without Claude Code.** You can start a group from a skill when there are no plugins, and `.claude/settings.local.json`
is not created when there is nothing to change. Choose the share folders (`.claude/skills`, `.agents/skills`) per project in
the Plugins & skills tab. If you don't choose, `.claude/skills` is used only when `~/.claude` exists. Folders you don't manage
get no links or Claude settings and are left out of the share check.

**Groups show what they do for other agents.** A group turns things off only in Claude Code. An applied group now lists the
skills other agents still read.

**Same-named skills match measured behavior.** Codex 0.166 reads every same-named skill with different content, and Antigravity
reads only the project one. Claude Code reads a plugin skill and a same-named skill separately, so the latter gets its own row
and switch. Identical copies and links stay on the plugin row. The false name-mismatch warning on these rows is gone.

**Groups remember the source file.** When same-named skills differ you pick the file. A broken link is replaced with the next
group's source. If a link can't be removed or a different folder is in the way, nothing is deleted and the group reports that
it was only partly applied.

**Linked skill folders are recognized.** A project whose `.agents/skills` points at `.claude/skills` showed its share checkboxes
as off and couldn't turn them on. Links to other places stay blocked.

## v0.6.4

**지침 탭에 관련 문서를 보여준다.** 지침 파일 본문에 경로나 링크로 적힌 문서를 그 파일 아래에 보여준다. 필요할 때
읽히는 문서라 시작 합계에는 넣지 않고, 지침 파일의 폴더와 프로젝트 안의 `.md`, `.mdc`, `.txt`만 표시한다.

**Gemini CLI 행을 없앴다.** 무료 등급과 Google One은 2026년 6월 Antigravity CLI로 교체됐다. `GEMINI.md`는 Antigravity
파일로 표시하고, `.gemini/skills`와 Gemini CLI 설정은 더 읽지 않는다.

**Codex 집계를 측정한 동작에 맞췄다.** v0.6.3의 틀린 수정을 바로잡았다. 프로젝트 폴더에 빈 `AGENTS.override.md`가
있으면 Codex는 같은 폴더의 `AGENTS.md`를 읽지 않는다. 대체 파일 이름과 크기 한도를 반영하고, 프로젝트
`.codex/skills`와 `$CODEX_HOME/skills`도 Codex가 읽는 것으로 표시한다.

**Claude Code 집계를 더 맞췄다.** `name-only` 스킬은 「이름만」으로 표시하고 설명을 세지 않는다. 블록 HTML 주석을
세지 않는다. 승인되지 않은 프로젝트 밖 가져오기와 규칙 링크는 합계에서 빼고 「적용 미확인」으로 표시한다.

**설치와 서비스.** 첫 설치에 예시 그룹 `dev`, `video`를 만들지 않는다. 이미 있는 `modes.json`은 그대로 둔다.
Homebrew 설치본 옆에 옛 `com.agent-hud` 설정이 남아 있으면 경고와 끄는 명령을 보여준다.

**The Instructions tab shows related documents.** Documents mentioned by path or link in an instruction file appear
under that file. They are read only when needed, so they stay out of the startup totals, and only `.md`, `.mdc` and
`.txt` files inside the instruction file's folder or the project are shown.

**The Gemini CLI row is gone.** Unpaid and Google One users were moved to Antigravity CLI in June 2026. `GEMINI.md` is
shown as an Antigravity file, and `.gemini/skills` and Gemini CLI settings are no longer read.

**Codex totals follow measured behaviour.** This corrects a wrong fix in v0.6.3: an empty `AGENTS.override.md` in a
project folder stops Codex from reading `AGENTS.md` in that folder. Fallback file names and the size limit now apply,
and project `.codex/skills` and `$CODEX_HOME/skills` are shown as read by Codex.

**Closer Claude Code totals.** `name-only` skills show as name only and their descriptions are not counted. Block HTML
comments are not counted. Unapproved imports and rule links outside the project leave the totals and show as not
confirmed.

**Install and service.** First install no longer creates the example groups `dev` and `video`; an existing `modes.json`
stays. A Homebrew install warns and shows the stop command if settings for the old `com.agent-hud` service remain.

## v0.6.3

**에이전트마다 실제로 읽는 지침과 스킬에 더 가깝게 맞췄다.** Claude Code는 상위 폴더 지침, `.claude/CLAUDE.md`,
`.claude/rules/`, `AGENTS.md` 대체를 집계한다. Codex는 Git 루트부터 폴더마다 고르고 빈 파일을 건너뛴다.
Antigravity는 지침과 `always_on` 규칙을 집계하고, agy CLI 스킬 경로도 읽는다. Codex, Gemini CLI, Copilot이 자체
설정으로 끈 스킬은 읽어서 표시와 집계에서 뺀다. HUD가 그 설정을 바꾸지는 않는다.

**그룹을 해제하면 적용 전 상태로 돌아간다.** 그룹이 쓴 플러그인과 스킬 값을 되돌리고, 적용 뒤 직접 바꾼 값은
남긴다. 이전 버전에서 적용한 그룹은 적용 전 값이 기록돼 있지 않아 해제해도 그대로 둔다.

**같은 이름의 스킬은 링크이거나 내용이 같을 때만 합친다.** 내용이 다르면 행을 나눈다.

**`agent-hud --version`이 버전을 출력한다.** 서버를 띄우고 끝나지 않던 문제를 고쳤다. 모르는 인자는 서버를 띄우지
않고 사용법을 출력한 뒤 끝난다. 새 형식 `modes.json`에서 플러그인 행의 그룹 표시가 사라지던 문제도 고쳤다.

**Closer to what each agent actually reads.** Claude Code totals include parent folders, `.claude/CLAUDE.md`,
`.claude/rules/` and the `AGENTS.md` fallback. Codex picks one file per folder from the Git root and skips empty files.
Antigravity totals include instructions and `always_on` rules, and agy CLI skill paths are read. Skills that Codex,
Gemini CLI or Copilot disabled in their own settings are read and left out of the display and totals. HUD does not
change those settings.

**Unassigning a group restores the previous state.** Plugin and skill values the group wrote go back, and values you
changed yourself afterwards stay. Groups applied by an earlier version have no recorded values, so unassigning leaves
their settings as they are.

**Skills with the same name merge only when linked or identical.** Different content gets its own row.

**`agent-hud --version` prints the version.** It used to start the server and never return. Unknown arguments now print
usage and exit without starting the server. The group label on plugin rows no longer disappears with the new
`modes.json` format.

## v0.6.2

**Claude Code가 실제로 읽는 지침과 스킬에 표시와 집계를 맞췄다.** 지침 탭과 머리글이 `claudeMdExcludes`를
반영한다. 제외된 파일과 그 파일로만 닿는 `@` 대상은 합계에서 빠지고, 목록에는 「Claude Code에서 제외」로 남는다.
`skillOverrides`가 `off`인 스킬은 머리말이 수동 전용이어도 「제외」로 보이고, 스위치로 제외하고 되돌릴 수 있다.
`disable-model-invocation` 스킬은 읽히는 스킬 수와 토큰에서 빠진다. `@` 가져오기는 Claude Code v2.1.314에서
측정한 규칙을 따른다. 문장 속 `@`, 공백, 다른 이름의 파일, 링크된 파일을 네 단계까지 따라가고, 코드 영역과
따옴표로 감싼 경로는 건너뛴다.

**Display and totals now match what Claude Code actually reads.** The instructions tab and header honour
`claudeMdExcludes`: excluded files, and `@` targets reached only through them, leave the totals and stay listed as
"excluded from Claude Code". A skill with `skillOverrides: off` shows as excluded even when its frontmatter makes it
manual-only, and the switch can exclude and restore it. `disable-model-invocation` skills no longer count toward
loaded skills or tokens. `@` imports follow rules measured on Claude Code v2.1.314: mid-sentence `@`, escaped spaces,
any file name and linked files up to four hops, skipping code regions and quoted paths.

## v0.6.1

**설명 문구를 줄이고 풀어 썼다.** 스킬 탭에서 에이전트별 스킬 토큰 문장을 지웠다(머리글 표가 같은 내용을 보여준다).
그룹 탭 맨 위에 그룹이 무엇인지 한 줄 캡션을 넣었다. 「스위치는 다음 세션부터, 나머지는 바로」 띠를
어떤 조작이 언제 적용되는지 보이게 풀어 썼다.

**Less text, plainer text.** The per-agent skill-token sentence in the Skills tab is gone (the header table
already shows it). The Groups tab starts with a one-line caption saying what a group is. The "switches apply
next session" banner now says which actions apply when.

## v0.6.0

**지침 파일이 서로 어떻게 이어져 있는지 보여준다.** 에이전트 지침 탭이 「이 컴퓨터 전체」와 「이 프로젝트」로
나뉘고, 다른 파일을 읽는 파일(심볼릭 링크, `CLAUDE.md`·`CLAUDE.local.md`의 `@경로` 줄)은 그 파일 아래에
들여 쓰며 실제 `@경로`·링크 화살표를 이름 옆에 보여준다. 가져오거나 링크한 파일은 목록에 없어도 행으로 보이고,
사용자 전역의 `~/.codex/AGENTS.md`와 `~/.gemini/GEMINI.md` 행이 생겼다. 어느 쪽이 원본인지는 정하지 않는다.

**Each instruction file shows how it is connected to the others.** The Agent instructions tab is split
into "This computer" and "This project", and a file that reads another one (a symlink, or a `CLAUDE.md` /
`CLAUDE.local.md` with `@path` lines) is nested under it with the actual `@path` or arrow shown. Imported and linked files get a row
even when they are not in the scan list, and the user-level `~/.codex/AGENTS.md` and `~/.gemini/GEMINI.md`
have rows now. Which file is the source of truth is not decided.

**머리글에 에이전트마다 세션 시작 때 읽히는 지침·스킬 수와 토큰을 보여준다.** 「로컬 대시보드」 자리에
표가 들어갔다. 지침 파일은 본문 전체를 세고, 세션 시작 때 읽히는 파일(전역·프로젝트 루트·`CLAUDE.md`의
`@` 가져오기)만 센다. 플러그인 밖 스킬의 「다른 에이전트도 쓰게 만듦」 옆 `?`를 누르면 기술 설명이 펼쳐진다.

**The header shows, per agent, the instruction files and skills read at session start and their tokens.**
It replaces the "local dashboard" tagline. Instruction files are counted in full, and only files read at
session start count (user-level, project root, and `CLAUDE.md` imports). A `?` next to "let other agents
use it" opens the technical explanation.

**「지금 업데이트」를 누르면 토큰 세기 도구가 없을 때 같이 준비한다.** Homebrew 설치본에서 터미널 없이
숫자를 볼 수 있다. 준비에 실패해도 업데이트는 그대로 끝난다.

**Update now also sets up token counting when it is missing.** A Homebrew install can see the numbers
without a terminal. If the setup fails the update still completes.

**플러그인 밖 스킬을 프로젝트마다 수동 전용으로 둘 수 있다.** 스위치가 켜짐 · 수동 · 꺼짐 세 단계가
됐다. 수동은 `skillOverrides`에 `user-invocable-only`를 써서 `/이름`으로 부를 때만 읽히게 한다.
`SKILL.md`에 `disable-model-invocation: true`가 있는 스킬은 수동으로 표시만 한다.

**A skill outside a plugin can be manual-only per project.** The switch now has three positions, ON,
MANUAL and OFF. MANUAL writes `user-invocable-only` to `skillOverrides`, so the skill loads only when
you type `/name`. A skill whose `SKILL.md` sets `disable-model-invocation: true` is shown as MANUAL and
left alone.

**스킬마다 이름+설명의 참고용 토큰 수를 센다.** 전에는 로드하는 스킬 수에 100을 곱한 어림값이었다.
`agent-hud tokens setup`을 한 번 실행하면 `o200k_base`로 찾은 모든 스킬(다른 에이전트만 보는 것,
꺼진 플러그인의 것 포함)의 `name` + 줄바꿈 + `description`을 이 컴퓨터에서 센다. 스킬 본문은 세지 않고,
에이전트별 합계는 지금 설정에서 볼 수 있는 스킬의 합이며 실제 세션 사용량이나 청구액이 아니다.
준비하기 전에는 어림값 대신 "측정하지 않았다"와 명령을 보여준다. 8,000자를 넘는 설명도 끝까지 읽고, 설명 안의 `---`는 경계로 보지 않으며 닫히지 않은 머리말은 못 읽은 것으로 둔다. 일부만 센 값은 "전체 합계가 아닙니다"로 구분하고, 다른 파이썬으로 `tokens setup`을 다시 돌리면 venv를 그 파이썬으로 다시 만든다.

**Each skill gets a reference token count for its name and description.** It used to be the number of
loaded skills times 100. Run `agent-hud tokens setup` once and every skill found, including ones only
other agents see and ones in switched-off plugins, is counted on this computer with `o200k_base`: `name`,
a line break, `description`. The skill body is not counted, per-agent totals are the skills each agent can
see with the current settings, and none of it is actual session usage or billing. Until set up, the page
says it is not measured and shows the command instead of an estimate. Descriptions longer than 8,000
characters are read to the end, `---` inside a description is not a delimiter, and unclosed frontmatter counts as unreadable. A partial count is labelled as a subtotal rather than a total, and rerunning `tokens setup` with another Python rebuilds the venv for it.

## v0.5.0

**같은 저장소의 다른 작업 폴더(Git worktree)에도 스킬을 공유할 수 있다.** 전에는 worktree를 새로
만들 때마다 스킬을 다시 공유해야 했다. **플러그인 & 스킬** 탭에서 **같은 저장소의 worktree**를 펼치면
작업 폴더마다 스킬이 있는지 보이고, 고른 스킬을 고른 폴더에 추가할 수 있다. 이미 있는 폴더와 링크는
바꾸지 않고 없는 것만 채운다.

**새 worktree에 자동으로 적용할 수 있다.** 스킬을 고르고 **저장하고 새 worktree에 자동 적용**을 누르면,
HUD가 떠 있는 동안 15초마다 새 worktree를 찾아 같은 스킬을 넣는다. 첫 세션을 열기 전에 바로 넣으려면
그 폴더에서 `agent-hud worktrees apply`를 실행한다. `agent-hud worktrees`는 상태만 보여준다.

스킬 파일만 공유한다. 플러그인의 훅, MCP, 설정과 그룹의 플러그인 스위치는 옮기지 않는다.

**Share skills with other worktrees of the same repository.** You used to share skills again
for every new worktree. Open **Worktrees in this repository** on the **Plugins & skills** tab
to see which skills each worktree has, and add the ones you pick to the worktrees you pick.
Existing folders and links are left alone; only missing ones are added.

**Apply to new worktrees automatically.** Pick skills and click **Save and enable for new
worktrees**: while HUD is running it checks for new worktrees every 15 seconds and adds the
same skills. To add them before the first session starts, run `agent-hud worktrees apply` in
that folder. `agent-hud worktrees` only prints the state.

Only skill files are shared. Plugin hooks, MCP servers, settings and a group's plugin switches
are not moved.

## v0.4.3

**사이드바에서 프로젝트를 목록에서 뺄 수 있다.** 전에는 한 번 올라간 프로젝트를 뺄 방법이 없었다.
프로젝트 줄에 마우스를 올리면 × 버튼이 보인다. 목록에서만 빼고 폴더와 그 안의 설정은 그대로 둔다.
그 폴더에서 세션을 다시 열면 목록에 다시 올라온다.

**그룹에 플러그인이나 스킬을 추가하면 바로 목록에 보인다.** 전에는 저장은 됐는데 화면의 다른 곳을
누르기 전까지 새 줄이 나타나지 않아서, 추가가 안 된 것처럼 보였다.

**You can remove a project from the sidebar.** There was no way to take a project off the list
once it was there. Hover over a project and click ×. It only leaves the list; the folder and
its settings stay as they are. Opening a session in that folder adds it back.

**Adding a plugin or skill to a group shows it right away.** It was saved, but the new row
didn't appear until you clicked somewhere else on the page, so it looked like nothing happened.

## v0.4.2

**설치본이 마지막으로 확인한 최신 버전보다 새것이면 업데이트 알림이 뜨지 않는다.** 최신 버전은 하루에
한 번만 확인한다. 그 사이에 `brew upgrade`로 먼저 올리면 "새 버전이 나왔습니다: v0.4.0 (지금은 v0.4.1)"처럼
옛 버전을 권했고, 버튼을 누르면 "Homebrew does not have the new version yet"으로 실패했다.

**No update notice when the installed version is newer than the last one checked.** The
latest version is checked once a day. Upgrading with `brew upgrade` in between made the notice
offer the older version ("v0.4.0 is out, you're on v0.4.1"), and its button failed with
"Homebrew does not have the new version yet".

## v0.4.1

**세션 여러 개를 한꺼번에 열면 사이드바의 프로젝트 목록이 비던 문제를 고쳤다.** 두 곳이 동시에
목록 파일을 쓰면 파일이 깨졌고, 그다음 읽는 쪽이 빈 목록으로 알고 그 위에 새로 써서 그전까지
쌓인 프로젝트가 전부 사라졌다. 그룹 파일도 같은 방식으로 쓰도록 고쳤다. 이미 사라진 프로젝트는
세션을 다시 열거나 "+ 폴더 추가"로 넣으면 돌아온다.

**"+ 폴더 추가"가 Finder의 폴더 고르기 창을 띄운다.** 전에는 경로를 직접 입력해야 했다. Finder 창을
띄울 수 없는 환경에서는 전처럼 경로를 입력받는다.

**Opening several sessions at once no longer empties the sidebar's project list.** Two writes
to the list at the same moment could corrupt the file, and the next reader took it as empty
and wrote over it, dropping every project added before. Group files are now written the same
safe way. Projects already lost come back when you open a session there again or add them
with "+ add a folder".

**"+ add a folder" opens the Finder folder picker.** You used to type the path. Where the
picker can't open, it still asks for the path.

## v0.4.0

**Homebrew로 설치했다면 업데이트 알림의 버튼 하나로 업데이트된다.** "지금 업데이트"를 누르면
대시보드가 `brew update`와 `brew upgrade agent-hud`를 실행하고 새 코드로 다시 뜬다. git으로
설치했다면 AI 에이전트에게 보낼 업데이트 요청 문장을 복사해 준다. README에 에이전트가 따라 할
설치·열기·업데이트 절차를 적었다.

**With a Homebrew install, one button in the update notice updates it.** "Update now" runs
`brew update` and `brew upgrade agent-hud`, then restarts the dashboard on the new code.
A cloned install gets a button that copies an update request for your AI agent. The README
now has install, open, and update steps written for an agent to follow.

**주소가 `127.0.0.1:41717`로 고정된다.** 전에는 7717에서 시작해 자리가 차 있으면 다음 번호로
밀려서, 북마크와 앱으로 설치한 아이콘이 다른 프로그램을 열 수 있었다. 이제 다른 프로그램이
41717을 쓰고 있으면 비기를 기다리고 로그에 알린다. `AGENT_HUD_PORT`로 바꿀 수 있다. 또 그 포트에
응답하는 게 Agent HUD일 때만 이미 떠 있다고 본다. 전에는 열려 있기만 하면 떠 있다고 보고 끝내서,
다른 프로그램이 그 포트를 쓰면 서버가 뜨자마자 끝나기를 반복했다.

**한 프로젝트 안에만 있는 스킬도 그룹에 넣는다.** 전에는 플러그인과 사용자 스킬 폴더의 스킬만
그룹 후보였다. 이제 사이드바의 프로젝트 안에 실제 폴더로 놓인 스킬도 목록에
나오고, 그룹을 적용한 다른 프로젝트에는 그 폴더를 가리키는 링크가 걸린다.

**그룹의 "플러그인 또는 스킬 추가" 목록이 몇 초 만에 닫히던 문제를 고쳤다.** 화면이 주기마다 탭을
통째로 다시 그리면서 펼쳐 둔 목록도 새로 만들었다. 이제 탭 안의 목록이나 입력 칸을 쓰는 동안에는
다시 그리지 않는다.

**`agent-hud open`으로 대시보드를 연다.** 떠 있으면 브라우저 탭을 열고, 꺼져 있으면 띄운 뒤 연다.

**응용 프로그램 폴더에 Agent HUD 앱이 생긴다.** `brew install --cask ganggangstone/tap/agent-hud-app`로
설치하면 Launchpad에서 누를 수 있는 앱 아이콘과 `agent-hud` 명령이 함께 깔린다. 앱은 `agent-hud open`을
실행한다.

**The address is fixed at `127.0.0.1:41717`.** It used to start at 7717 and move up when
that port was taken, so bookmarks and the installed app could open another program. Now, if
another program holds 41717, the dashboard waits for it and says so in the log;
`AGENT_HUD_PORT` changes the port. It also treats the port as its own only when Agent HUD
answers there. Before, any open port counted, so another program on it made the server exit
on every start.

**Skills that live inside one project can go into a group.** Only plugin skills and user
skill folders used to be candidates. A skill kept as a real folder inside a project in the
sidebar now appears in the list, and other projects the group is applied to get a
link to that folder.

**The "add a plugin or skill" list in a group no longer closes after a few seconds.** The
page redrew the whole tab on every refresh, replacing the open list. It now skips the redraw
while you are using a list or text field in the tab.

**`agent-hud open` opens the dashboard,** starting it first if it is not running.

**An Agent HUD app in Applications.** `brew install --cask ganggangstone/tap/agent-hud-app`
installs an app icon you can click in Launchpad along with the `agent-hud` command. The app
runs `agent-hud open`.

## v0.3.0

**플러그인 밖 스킬도 프로젝트마다 켜고 끈다.** `~/.claude/skills`나 프로젝트에 직접 둔 스킬에
켜짐/꺼짐 스위치가 생겼다. 프로젝트의 `.claude/settings.local.json`에 `skillOverrides`로 쓰고,
Claude Code에만 적용된다. 그룹을 적용하면 그룹에 없는 플러그인 밖 스킬도 꺼진다. 플러그인에 든
스킬은 전처럼 플러그인째 켜고 끈다.

**Skills outside a plugin can be switched per project.** Skills in `~/.claude/skills` or in
the project now have an ON/OFF switch, written as `skillOverrides` in the project's
`.claude/settings.local.json`; it applies to Claude Code only. Applying a group also turns
off skills outside a plugin that aren't in the group. Skills inside a plugin still go on
and off with their plugin.

### 문서 / Docs

README의 그룹 절에 그룹이 어느 에이전트에 적용되는지, 여러 에이전트를 쓸 때 스킬을 어느 폴더에
두면 프로젝트마다 나뉘는지를 적었다.

The README's groups section now says which agents a group applies to, and which folder to
keep skills in so they split per project across agents.

## v0.2.1

**업데이트 확인을 하루에 한 번만 한다.** 12시간마다 하던 확인을 하루에 한 번으로 줄였다.
서버가 다시 켜져도(로그인, 재시작) 마지막 확인에서 하루가 지나기 전에는 확인하지 않는다.

**Update checks run once a day.** Down from every 12 hours, and a restarted server (login,
relaunch) no longer checks again until a day has passed since the last check.

### 고친 것 / Fixed

- `.claude/settings.json`이 `[]`처럼 JSON 객체가 아니면 그 프로젝트 화면 전체가 비던 문제
  — a settings file that wasn't a JSON object (such as `[]`) blanked the whole project view
- Homebrew 설치 안내의 훅이 서비스가 꺼져 있을 때 세션 시작을 붙잡던 문제. 이미 넣어 둔
  훅은 명령 앞에 `nohup `, 끝에 ` & disown`을 붙이면 된다
  — the hook printed by the Homebrew install could hold up session start while the service
  was stopped; for a hook you already added, prefix the command with `nohup ` and end it
  with ` & disown`

### 문서 / Docs

README 빠른 시작을 세 단계로 줄이고 Homebrew를 기본 설치로 두었다. 훅은 선택 사항이다.
README와 랜딩 맨 위에 데모 GIF를 넣고, 코드와 다르던 문장을 고쳤다.

The README quickstart is down to three steps with Homebrew as the default install, and the
hook is optional. The README and landing pages open with a demo GIF, and sentences that
didn't match the code were corrected.

## v0.2.0

**프로젝트를 왼쪽 사이드바에서 고른다.** 드롭다운이던 것을 즐겨찾기·최근·검색이 있는
사이드바로 바꿨다. 이름이 같은 폴더가 여러 워크스페이스에 있으면 상위 폴더명으로 구분한다.

**Pick a project from the left sidebar.** The dropdown is now a sidebar with favourites,
recents and search. Folders that share a name across workspaces are told apart by their
parent folder.

**헤더에 '앱으로 설치' 버튼이 생겼다.** Chrome과 Edge는 한 번에 설치되고, 그 API가 없는
브라우저(Safari 등)는 버튼을 누르면 직접 하는 방법을 알려준다. 창 테두리 없이 아이콘을 가진
창으로 뜬다.

**An "Install app" button in the header.** Chrome and Edge install it in one step;
browsers without that API (Safari among them) show you where their own manual step is.
You get a window with no browser chrome and its own icon.

**효과가 없던 스킬 차단 스위치를 없앴다.** 직접 돌려보니 `permissions.deny`는 호출만 막고
스킬 목록에서는 빼지 못해 토큰이 줄지 않았다. 이 도구의 목적이 토큰 절감이라 스위치를
없앴고, 예전 버전이 써둔 항목은 서버가 시작할 때 정리한다. 자세한 것은 `docs/ADR.md` 10번.

**The per-skill block switch is gone.** Running it showed that `permissions.deny` blocks
the call but leaves the skill in the list, so it saved no tokens. Saving tokens is the
point of this tool, so the switch went; entries written by older versions are cleaned up
at startup. See section 10 of `docs/ADR.md`.

**Antigravity가 읽는 스킬 폴더를 배지에 반영한다.** `~/.gemini/config/skills/`를 보고
`~/.agents/skills/`는 안 읽는다는 것을 확인해 반영했다.

**Badges now know where Antigravity looks.** It reads `~/.gemini/config/skills/` and not
`~/.agents/skills/`, confirmed by running it.

**색과 마크를 바꿨다.** GitHub 다크모드 같던 파란색을 걷어내고 올리브·머스타드로 옮겼다.
헤더에는 흘수선 마크가 붙었다.

**New colours and mark.** The GitHub-dark-mode blue is gone, replaced by olive and
mustard. The header carries a load-line mark.

### 고친 것 / Fixed

- 업데이트 알림이 `install.sh` 재실행과 `brew upgrade`를 함께 안내하도록
  — the update notice now points at both `install.sh` and `brew upgrade`

### 문서 / Docs

랜딩 페이지(영어·한국어)와 결정 기록을 새로 썼다. 검사와 릴리스는 이제 GitHub Actions에서
돈다.

The landing pages (English and Korean) and the decision record were rewritten. Checks and
releases now run on GitHub Actions.

## v0.1.0

첫 공개. / First release.
