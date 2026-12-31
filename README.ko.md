<p align="center">
  <a href="README.md"><img src="https://img.shields.io/badge/English-read-555?style=for-the-badge" alt="English"></a>
  <a href="README.ko.md"><img src="https://img.shields.io/badge/%ED%95%9C%EA%B5%AD%EC%96%B4-%EC%84%A0%ED%83%9D%EB%90%A8-2ea44f?style=for-the-badge" alt="한국어"></a>
</p>

<p align="center"><b>For English, click the <a href="README.md">English</a> button above.</b></p>

<p align="center">
  <img src="docs/images/banner.svg" alt="Agent HUD" width="100%">
</p>

<p align="center">코딩 에이전트 세션마다 무엇을 하고 있는지, 프로젝트마다 어떤 스킬을 읽는지 보여주는 로컬 대시보드</p>

<p align="center">
  <a href="https://ganggangstone.github.io/agent-hud/ko/">웹사이트</a> ·
  <a href="../../releases">릴리스</a> ·
  <a href="../../issues">이슈</a>
</p>

<p align="center">
  <img src="docs/images/demo-ko.gif" alt="워크트리 탭에 세션 20개와 단계가 보이고(전체 20, 작업 중 15, 승인 대기 2), 이어서 스킬 하나를 다른 에이전트와 공유하고 frontend 작업 그룹을 적용해 세션 시작 때 읽는 스킬이 60개에서 6개로 줄어든다" width="880">
</p>

영상: [에이전트 세션 보기](https://youtu.be/-KXdw5eqvUg) · [스킬과 작업 그룹](https://youtu.be/M7DzfMXJric)

워크트리마다 에이전트 세션을 여러 개 띄워 두면 어느 세션이 일하는 중인지, 어느 세션이 승인을
기다리는지, 각각 무슨 일을 하는지 알기 어렵다. **워크트리** 탭은 프로젝트에서 관측한 세션을
워크트리별로 모아, 세션마다 상태(작업 중, 승인 대기, 대기)와 지금 하는 작업, 지나온 단계(예: plan,
implement, test, review)를 보여준다. Codex, Claude Code, Antigravity CLI, Pi는 **개요**에서 연결하고,
단계는 Claude Code와 Codex 세션에서 기록된다.

프로젝트마다 스킬도 관리한다. 스위치 하나로 스킬을 Codex 등 다른 에이전트와 함께 쓸 수 있다.
작업에 필요한 플러그인과 스킬을 작업 그룹으로 저장해 프로젝트에 적용하면 그 프로젝트의 Claude Code는 그 스킬만 읽는다.

코딩 에이전트는 세션을 시작할 때 읽을 수 있는 스킬의 이름과 설명을 컨텍스트에 넣는다.
그 세션에서 쓰지 않는 스킬 설명도 포함되어 입력 토큰이 낭비된다. 개발자의 컴퓨터에서는 스킬 60개의 이름과 설명이
총 18,938자였고, 토큰 수는 약 5,000~9,000개로 추정했다.
`claude plugin disable <플러그인> -s local`로 프로젝트마다 끌 수는 있지만 하나씩 꺼야 하고,
스킬이 아직 몇 개 읽히는지는 보이지 않는다.
Agent HUD는 프로젝트마다 스킬이 몇 개 읽히는지 보여준다.

## 빠른 시작 (macOS)

AI 코딩 에이전트를 쓰고 있다면 설치를 통째로 맡길 수 있다. Claude Code, Codex 등 쓰는
에이전트에 이렇게 말하면 된다.

> https://github.com/ganggangstone/agent-hud 에서 Agent HUD를 설치해줘. README의 ["For AI agents" 절](README.md#for-ai-agents)을 따라줘.

대시보드에서 프로젝트를 먼저 등록한다. Homebrew 또는 `install.sh`로 설치한 뒤 `agent-hud`를 쓴다. `activity hooks PROVIDER`의 훅을 승인받아 합친 뒤 `activity enable PROVIDER PROJECT`로 켜며, `groups save main PROJECT`는 현재 Claude Code 스위치를 저장한다.

직접 설치하려면:

1. Homebrew로 설치한다. 응용 프로그램 폴더에 Agent HUD 앱이 생기고 `agent-hud` 명령도 깔린다.

   ```bash
   brew install --cask ganggangstone/tap/agent-hud-app
   ```

2. Launchpad나 응용 프로그램 폴더에서 **Agent HUD**를 연다. 브라우저에 대시보드
   (<http://127.0.0.1:41717>)가 열린다. 사이드바의 "+ 폴더 추가"로 작업 중인 프로젝트 폴더를 넣는다.
   Claude Code를 쓴다면 설치할 때 나온 훅 설정을 `~/.claude/settings.json`에 넣어 두면 이
   단계를 건너뛸 수 있다. 세션을 연 폴더가 알아서 들어간다. Agent HUD는 디스크를 뒤져 프로젝트를
   찾지 않는다. 사이드바에는 이 두 방법으로 들어온 폴더만 나오므로, 훅을 넣기 전에 열었던
   프로젝트는 "+ 폴더 추가"로 한 번 넣어야 한다.
3. 프로젝트를 고르고 세션 시작 현황을 본다. **플러그인 & 스킬 → 스킬 공유**에서 필요한 스킬을 연결한다. **지침**에서 현재 파일을 보거나, **지침·스킬 공유 요청문 복사**로 에이전트와 변경안을 검토한다.
4. **작업 그룹으로 저장**에서 프로젝트 스킬을 고르고, 필요하면 작업 지침을 적는다. 저장한 그룹을 **적용**하고 에이전트별 결과와 새 세션을 확인한다.

## 설치

위 명령은 Homebrew 패키지 두 개를 설치한다. 대시보드와 명령을 담은 `agent-hud` formula,
그리고 `agent-hud open`을 실행하는 앱 아이콘인 `agent-hud-app` cask다. 명령만 쓰려면:

```bash
brew install ganggangstone/tap/agent-hud
brew services start agent-hud
```

Homebrew를 쓰지 않는다면 저장소를 받아 설치 스크립트를 돌린다.

```bash
git clone https://github.com/ganggangstone/agent-hud.git agent-hud && cd agent-hud
./install.sh
```

설치 스크립트는 Agent HUD를 `~/.claude/tools/agent-hud/`에 복사하고, `launchd` 서비스로 등록한다. `~/.local/bin/agent-hud` 명령을 만들고 필요하면 PATH 추가 방법을 안내한다. 터미널을 닫아도 대시보드는
계속 실행되며, 프로세스가 종료되면 다시 시작된다. Homebrew로 설치하면 `agent-hud` 명령이 생기고,
같은 서버를 `brew services`가 띄운다.

대시보드에서 다루지 않는 설정은 [에이전트에게 붙여 넣는 문장](docs/GUIDE.ko.md#에이전트에게-붙여-넣는-문장)을 참고한다.

프로젝트를 고른 뒤 **개요** 탭에서 Codex, Claude Code, Antigravity CLI, Pi 세션을 관측할 수 있다. 카드의 **연결**을 열면 선택한 프로젝트용 명령을 확인할 수 있다. [연결 안내](docs/specs/2026-11-30-live-activity.md#connection)

## 화면 구성

<p align="center">
  <img src="docs/images/groups-ko.png" alt="작업 그룹 탭" width="560">
  <img src="docs/images/skills-ko.png" alt="플러그인 &amp; 스킬 탭: 스킬마다 에이전트 뱃지가 있다" width="560">
  <img src="docs/images/instructions-ko.png" alt="에이전트 지침 탭" width="560">
</p>

- **작업 그룹**: 작업에 맞는 스킬, 플러그인, 지침을 한 번에 적용하는 구성. 프로젝트에 적용하면 작업 그룹의 스킬을
  그 프로젝트의 스킬 폴더에 연결하고, 작업 그룹에 든 플러그인과 스킬만 켠다. 나머지 플러그인과
  플러그인 밖 스킬은 Claude Code에서 꺼진다. 다른 프로젝트는 그대로 둔다.
- **플러그인 & 스킬**: 설치된 스킬을 플러그인별로 보여준다. 선택한 프로젝트에서 그
  스킬을 읽을 수 있는 에이전트마다 뱃지가 붙는다. 플러그인과 플러그인 밖 스킬에는
  Claude Code용 스위치가 있다. 플러그인 밖 스킬의 스위치는 켜짐 · 수동(`/이름`으로 부를
  때만 읽힌다) · 꺼짐 세 단계다. `SKILL.md`에 `disable-model-invocation: true`가 있는 스킬은 수동과 꺼짐만 오갈 수 있다.
  `skillOverrides`가 `name-only`면 "이름만"으로 표시한다.
- **참고용 토큰 수**: 스킬마다, 찾은 모든 스킬의 합계, 에이전트별 합계를 보여준다.
  [토큰 수](#토큰-수)를 본다.
- **머리글**: 선택한 프로젝트에서 에이전트마다 세션을 시작할 때 읽고, 메시지를 보낼 때마다 다시 전달되는 양이다. 지침 파일 수, 스킬 수, 둘을 더한 대략의 토큰 수다. 지침 파일은 본문 전체를,
  스킬은 이름과 설명을 센다. 세션 시작 때 읽히는 파일만 세고 하위 폴더의 지침은 세지 않는다. Claude Code는 상위 폴더 지침, `.claude/CLAUDE.md`,
  규칙, `@` 가져오기를 포함하고, `claudeMdExcludes`로 제외한 파일과 승인되지 않은 프로젝트 밖 가져오기는 뺀다.
  에이전트별 규칙은 [docs/GUIDE.ko.md](docs/GUIDE.ko.md)에 있다.
- **에이전트 지침**: 프로젝트 안의 `CLAUDE.md`, `AGENTS.md`, `.cursor/rules/` 같은
  지침 파일 31종과 사용자 전역의 `~/.claude/CLAUDE.md`, `~/.codex/AGENTS.md`,
  `~/.gemini/GEMINI.md`를 찾아 크기와 수정 시각을 보여준다. 다른 파일을 읽는 파일은 그 파일
  아래에 들여 쓰고, 파일에 실제로 적힌 `@경로` 줄이나 링크 화살표를 이름 옆에 그대로 보여준다.
  본문에 경로나 링크로 적힌 문서는 "관련 문서"로 그 아래에 보여준다. 필요할 때 읽히는 문서라 시작 합계에는 없다.
  그래서 어느 파일들이 한 원본을 같이 쓰고 어느 파일이 혼자라서 갈라질 수 있는지가 한눈에 보인다.
  어느 파일이 원본인지는 Agent HUD가 정하지 않는다.
  한 가지 정리 방법은 [지침 파일을 어떻게 동기화할까](https://medium.com/@adventuresol/how-do-you-keep-instruction-files-agents-md-and-claude-md-in-sync-c335873b3966)에 있다.

## 토큰 수

플러그인 & 스킬 탭은 스킬마다 이름과 설명의 토큰 수를 센다. `SKILL.md`의 `name`, 줄바꿈,
`description`을 이어 붙인 글자를 `o200k_base` 토크나이저로 센 값이고 스킬 본문은 세지 않는다.
이 컴퓨터에서 센 참고용 숫자이며, 어느 제공자의 실제 계산이나 청구액이 아니고 세션이 스킬을
몇 개 올렸는지를 말해 주지도 않는다.

- 찾은 스킬은 전부 한 번씩 센다. 꺼진 플러그인의 스킬, Codex·Cursor·Copilot·
  Antigravity만 보는 스킬도 포함한다. 링크이거나 내용이 같으면 폴더가 두 곳이어도 한 스킬이고, 내용이 다르면 따로 센다.
- 에이전트별 수는 지금 설정에서 그 에이전트가 볼 수 있는 스킬 수이고, 토큰은 그중 센 스킬만 더한
  값이다. 플러그인을 끄거나 `skillOverrides`로 스킬을 끄거나 `disable-model-invocation`을 쓰면 Claude Code 합계에서만 빠지고, 링크로 그 스킬을 읽는 다른
  에이전트의 합계에는 남는다.
- 이름이나 설명이 없거나 읽지 못했거나 `---` 머리말이 닫히지 않은 스킬은 폴더 이름을 설명인 것처럼
  세지 않고 `토큰 미측정`으로 표시하며 토큰 합에서 뺀다. 찾은 스킬, 볼 수 있는 스킬로는 그대로
  센다. 일부를 못 센 경우 "센 스킬만의 토큰 수 ... 전체 합계가 아닙니다", 에이전트는 "17 · 4개 중
  3개만 측정"으로 표시하고, 하나도 못 셌으면 0 대신 "하나도 세지 못했습니다"라고 한다.

대시보드 자체는 파이썬만 있으면 된다. 세는 일은 `tiktoken` 패키지가 하고, `server.py` 옆
(또는 `AGENT_HUD_HOME`)의 전용 폴더에 한 번 설치한다.

```bash
agent-hud tokens setup                    # Homebrew
python3 server.py tokens setup            # 저장소를 받았다면 그 폴더에서
```

명령을 실행한 파이썬으로 `tokenizer-venv/`를 만들어 PyPI의 `tiktoken`을 그 안에 설치하고,
공개된 `o200k_base` 어휘 파일을 한 번 내려받아 `tokenizer-cache/`에 둔다. 전역에는 아무것도
설치하지 않고 스킬 글자는 컴퓨터 밖으로 나가지 않는다. 그 뒤로 세는 일은 오프라인으로 돈다.
준비하기 전에는 탭에 "측정하지 않았다"는 안내와 이 명령이 나온다. 어림값은 보여주지 않는다.
`./install.sh`도 이 설정을 실행하며 실패해도 설치는 계속한다. Homebrew 설치본에서는 대시보드의
「지금 업데이트」 버튼도 도구가 없으면 같이 준비한다. 최신 파이썬용 `tiktoken`이 없다면 `python3.13 server.py tokens setup`처럼 더 낮은 버전으로 실행한다. `tokenizer-venv/`가 다른
파이썬 버전으로 만들어졌다면 명령을 실행한 파이썬으로 다시 만든다(이미 venv인 폴더만 교체하고,
그 밖의 내용물이 있으면 오류로 멈춘다).

## 개념

| 개념 | 쓰는 도구 |
|---|---|
| [스킬](#스킬) | Agent Skills 표준을 따르는 모든 에이전트 |
| [지침 파일](#지침-파일) | 에이전트마다 따로, 파일 이름도 다름 |
| [플러그인](#플러그인) | Claude Code |
| [작업 그룹](#작업-그룹) | Agent HUD |

### 스킬

`SKILL.md` 파일이 든 폴더다. [Agent Skills](https://agentskills.io) 표준을 따르므로
다섯 에이전트가 같은 형식을 읽지만, 찾아보는 폴더는 다르다. 프로젝트 안에서 Claude
Code는 `.claude/skills/`를, Codex·Antigravity는 `.agents/skills/`를 읽고(Codex는 `.codex/skills/`도 읽는다), Cursor와 Copilot은 `.claude/skills/`와 `.agents/skills/`를 모두 읽는다. Agent HUD는 스킬을 복사하지 않고 두 폴더에 연결만 해서,
어느 폴더를 보는 에이전트든 같은 스킬을 읽는다. 링크를 따라 읽는지는 Claude Code·Codex·
Copilot에서 확인했고, Cursor는 아직 확인하지 않았다. Antigravity(agy 1.5.32)는 프로젝트 `.agents/skills/`의 링크가
작업 폴더 밖을 가리키면 읽지 않았다(`agy acp`로 확인, 대화형 화면은 미확인). 작업 폴더 안을 가리키거나 실제 폴더이면 읽었다.

플러그인에 들지 않은 스킬은 `~/.claude/skills/`에 있든 프로젝트 안에 있든 프로젝트마다 끄거나
수동 전용으로 둘 수 있다. Agent HUD가 프로젝트의 `.claude/settings.local.json`에
`skillOverrides`(`off` 또는 `user-invocable-only`)를 쓰고, 이 설정은 Claude Code만 읽는다.
수동 전용은 `/` 메뉴에는 남고 부르기 전까지 모델의 컨텍스트에는 안 올라간다. 스킬 파일을 고치지 않고도 머리말에 `disable-model-invocation: true`를 쓴 것과 같은 효과를 낸다.

Claude Code용 플러그인에 든 스킬은 그 플러그인이 켜져 있을 때 Claude Code만 읽는다(Codex와
Antigravity는 자기 플러그인을 따로 읽는다). 플러그인 & 스킬 탭의 체크박스를 누르면 프로젝트의 스킬 폴더에
연결되어, 다른 에이전트도 읽고(Antigravity는 위 링크 조건을 따른다) Claude Code는 플러그인이 꺼져 있어도 읽는다.

### 지침 파일

에이전트가 세션마다 읽는 마크다운 규칙 파일이다. Claude Code는 `CLAUDE.md`, Codex와
Cursor 등은 `AGENTS.md`, Cursor는 `.cursor/rules/`, Copilot은
`.github/copilot-instructions.md`를 읽는다. Agent HUD는 목록만 보여주고 고치지 않는다.

### 플러그인

스킬, 서브에이전트, 커맨드, 훅을 한꺼번에 설치하는 묶음이다. `claude plugin install`로
설치한다. Agent HUD에서 켜고 끈 값은 선택한 프로젝트의 `.claude/settings.local.json`의
`enabledPlugins`에만 적히므로, 다른 프로젝트는 바뀌지 않는다.

<a id="그룹"></a>

### 작업 그룹

글쓰기, 영상 편집처럼 작업별로 함께 쓰는 플러그인, 스킬, 지침을 묶는다.
Agent HUD에만 있고 `modes.json`에 저장된다.

작업 그룹에는 플러그인의 스킬, 사용자 스킬 폴더(`~/.claude/skills`, `~/.agents/skills` 등)의 스킬,
그리고 사이드바에 있는 프로젝트 가운데 한 곳 안에만 있는 스킬을 넣을 수 있다. 프로젝트 안에만 있는 스킬은 다른 프로젝트에 그 폴더를 가리키는 링크로 걸리므로, 그 프로젝트를 옮기거나 지우면 링크가 끊긴다. 이름이 같고 내용이 다르면 목록에서 파일을 고른다.

<a id="그룹-만들기"></a>

## 작업 그룹 만들기

1. 작업 그룹 탭에서 "+ 새 작업 그룹 만들기"를 누른다.
2. 이름을 적고 처음 넣을 플러그인이나 스킬을 고른다. 지침부터 넣으려면 선택을 비워 둔다.
3. 스킬이나 플러그인을 더 넣거나 **작업 지침 편집**을 눌러 마크다운을 저장한다. 구성원마다 항상 · 이름 칠 때만 · 제외를 고른다.
   제외는 작업 그룹에 남겨 두되 적용할 때는 없는 것처럼 다룬다. 플러그인은 항상 · 제외를 고르고, 펼치면 속 스킬마다 세 가지를
   고른다. 속 스킬 하나라도 이름 칠 때만이나 제외면, 적용할 때 그 플러그인을 끄고 남은 스킬을 `.claude/skills`에 연결한다
   (저장소의 `info/exclude`에 적는다). 그래서 `/플러그인:이름` 대신 `/이름`으로 부르고, 그 플러그인의 훅·명령·에이전트·MCP도 꺼진다.
   플러그인 밖 스킬은 따로 접힌 목록에 있고 항상이나 이름 칠 때만을 고르면 담긴다.
   Claude Code 내장 스킬과 이름이 같은 스킬은 내장을 가리지 않도록 `<플러그인>-<스킬>` 이름으로 연결한다. 업데이트로 설정해 둔 스킬이
   사라져도 플러그인은 계속 나눠 켜고 그 설정은 「없어짐」으로 보이며, 「항상」을 누르면 지워진다. 설치돼 있지 않은 구성원도 「없어짐」으로
   보이고, `.claude/skills`를 관리하지 않는 프로젝트에서는 카드가 설정이 적용되지 않는다고 알린다.
4. 사이드바에서 프로젝트를 고르고, 작업 그룹 탭에서 "이 프로젝트에 적용"을 누른다.

### 적용되는 에이전트

작업 그룹에 든 스킬은 지원하는 에이전트의 프로젝트 스킬 폴더에 연결된다. 작업 지침은 Codex가 읽는
프로젝트 지침에 추가된다. Claude Code는 같은 파일을 이미 읽고 있으면 그 본문을 쓰고, 별도
파일이 필요하면 프로젝트 규칙에서 읽는다. 공용 지침 파일은 다른 에이전트도 읽을 수 있다.
저장한 지침을 반영하려면 작업 그룹을 다시 적용하고 새 세션을 연다. 적용을 풀면 Agent HUD가 관리한 지침을 걷어낸다.

Agent HUD의 ON/OFF 스위치는 Claude Code 설정만 수정한다. 다른 에이전트의
개별 스킬 활성화 설정은 관리하지 않는다. 다만 작업 그룹을 바꾸면 프로젝트의 스킬 링크가
추가되거나 삭제되므로 다른 에이전트가 찾는 스킬 목록도 달라질 수 있다.

작업 그룹 카드는 에이전트마다 칸별로 지금 디스크 상태를 보여준다. 「자동 적용」「이미 충족」「적용 승인 필요」「복구 필요」「대상 없음」「누락 · 다시 적용」「실행 명령 필요」「이 폴더에서 관리 안 함」「HUD에서 미적용」으로 구분하며, 저장한 정의가 마지막 적용과 다르면 「정의 바뀜 · 다시 적용」으로 보이고 복사 명령도 주지 않는다.

| | 그룹 스킬이 보임 | 그룹 밖 스킬이 숨음 | 이름 칠 때만 | 플러그인 켜기·끄기 |
|---|---|---|---|---|
| Claude Code | 자동 | 자동 | 자동 | 자동 |
| Codex | 프로젝트 `.agents/skills`의 링크로 보임 | 승인 후 내장 전체 숨김 가능, 개별 전역 스킬은 실행 명령 필요(`codex -c`) | HUD에서 미적용 | 플러그인을 선택하고 승인하면 프로젝트 `.codex/config.toml`에 설정을 씀 |
| Antigravity | 프로젝트 안 링크로 보이며, 밖을 가리키면 `agy --add-dir`가 필요할 수 있음 | 승인 뒤 프로젝트 `.agents/skills.json`에 제외 이름을 씀 | HUD에서 미적용 | agy 플러그인을 선택하고 승인하면 프로젝트 `.agents/plugins.json`에 제외 이름을 씀 |
| Cursor, Copilot | 스킬을 읽는다 | Agent HUD로는 꺼지지 않는다 | – | – |

「HUD에서 미적용」은 Agent HUD가 아직 그 설정을 쓰지 않는다는 뜻이다. 그 CLI의 자체 설정으로는 되는 칸이 있다(아래).

적용한 작업 그룹 아래에 작업 그룹에 없는데 계속 읽히는 스킬을 에이전트별로 보여준다.
Codex는 프로젝트 설정으로 개별 전역 스킬을 끌 수 없어, 그 실행에서만 끄는 `codex -c ...` 명령을 복사하는 버튼을 함께 둔다. `-c`와 `-p`는 사용자의 기존 규칙에 합쳐지고, 충돌하면 `-c`가 이긴다(codex-cli 0.177.4 실측). 그래서 명령에는 아직 켜져 있는 그룹 밖 스킬을 끄는 규칙만 적는다.
Antigravity는 그룹 링크가 작업 폴더 밖을 가리키면 `agy --add-dir <링크 대상의 부모 폴더> ...` 명령을 복사하는 버튼을 둔다. Agent HUD는 명령을 복사만 하고 실행하지 않으며, 터미널의 `agent-hud apply`·`apply --repo`·`groups`와 MCP의 `get_active_task_group`·`set_active_task_group`도 같은 명령을 준다.
Codex 집계에는 Codex 플러그인과 내장 스킬도 들어간다. HUD는 승인 뒤 확인된 로컬 플러그인 설정과 그룹에서 내장이 필요하지 않을 때 내장 스킬 설정을 `.codex/config.toml`에 쓴다. Codex는 신뢰한 프로젝트에서만 이 설정을 적용한다. 사용자 설정에서 꺼 둔 플러그인은 미리보기에서 해당 항목을 명시적으로 켜지 않으면 보호하며, 추적 파일은 파일별 승인이 필요하다. 해제하면 HUD가 쓴 값만 되돌린다. 원격 플러그인과 플러그인의 앱·MCP 효과는 확인하지 않았다.

파일별 승인은 현재 계획이 미리보기와 같은지 확인하며, 사람이 승인했다는 증거는 아니다. 같은 컴퓨터의 프로그램이나 AI가 승인 값을 보낼 수 있고 파일을 직접 고칠 수도 있으므로, 이 확인은 HUD의 의도하지 않은 쓰기를 막는 장치이지 보안 경계는 아니다. AI에게 맡길 때는 AI가 대신 승인할 수 있음을 알고 사람이 diff를 확인한다. 팀이 커밋하는 파일은 승인 창에서 파일마다 체크하며 변경이 Git diff에 나타난다. HTTP와 CLI 경로는 [가이드](docs/GUIDE.ko.md#에이전트별-표)에 적었다.

Agent HUD가 하지 않는 일과 각 CLI가 자체 설정으로 할 수 있는 일은 다르다. Codex 0.177.4는 신뢰한 프로젝트의 `.codex/config.toml`로 플러그인(`[plugins."이름@마켓"] enabled`)과 내장 스킬 전체(`[skills.bundled] enabled = false`)를 끌 수 있고, 스킬 하나는 실행 인자(`-p`, `-c`)로만 끌 수 있다. Antigravity 1.5.32는 프로젝트 `.agents/skills.json`의 최상위 `exclude`로 전역(`~/.gemini/config/skills`, `~/.agents/skills`)·내장·프로젝트 스킬을, `.agents/plugins.json`의 최상위 `exclude`로 플러그인을 모델 목록에서 뺀다(`~/.gemini/antigravity-cli/skills`의 스킬과 플러그인 속 스킬 하나는 빠지지 않았다). 머리말 `disable-model-invocation`은 Antigravity가 따른다. Agent HUD는 미리보기와 승인 뒤 이 프로젝트 제외 설정을 쓰고, 그룹을 풀 때 HUD가 넣은 항목만 되돌린다. Git 추적 파일은 파일별 승인이 필요하다. `entries`·`inherits`로 추가한 플러그인 경로가 있으면 플러그인 쓰기를 막고 이유를 표시한다. 위 제외 효과는 agy 1.5.32·1.6.0의 `agy acp`로 확인했으며 대화형 화면은 확인하지 않았다.

링크를 만들 폴더는 플러그인·스킬 탭에서 프로젝트마다 고른다. 고르지 않으면 `~/.claude`가 있을 때만 `.claude/skills`를 쓴다. `.claude/skills`를 빼면 작업 그룹이 Claude Code 설정도 쓰지 않는다.
Claude Code 없이 쓰다가 설치하면 빠진 링크를 안내하고, 누를 때만 연결한다.

플러그인 스킬의 공유 체크박스는 `.agents/skills`에만 링크한다. `.claude/skills`에 있는 링크는 Claude Code가 플러그인과 별개로 읽으므로, 플러그인을 꺼도 읽히고 자기 행의 스위치로 끈다.

여러 에이전트를 같이 쓴다면 스킬을 `~/.claude/skills`에 두고 작업 그룹으로 연결하는 게 좋다.
Codex·Antigravity는 `~/.claude/skills`를 읽지 않아 작업 그룹으로 연결한 프로젝트에서만 그 스킬을 읽고(Antigravity는 위 링크 조건), Claude Code는
프로젝트마다 켜고 끌 수 있다. `~/.agents/skills`에 둔 스킬은 Codex와 Antigravity가 모든
프로젝트에서 읽는다. Cursor와 Copilot은 두 폴더를 모두 전역으로 읽어서 프로젝트마다 나눌 수 없다.

터미널에서도 할 수 있다. Homebrew로 설치했다면 `python3 …/server.py` 대신 `agent-hud`를
쓴다.

```bash
python3 ~/.claude/tools/agent-hud/server.py groups          # 작업 그룹 목록
python3 ~/.claude/tools/agent-hud/server.py apply dev       # 현재 폴더에 "dev" 작업 그룹 적용
python3 ~/.claude/tools/agent-hud/server.py apply --off     # 관리한 지침과 링크를 지우고 설정을 되돌린다
```

에이전트로 작업 그룹을 조회하거나 전환하려면 [MCP 연결 방법](docs/GUIDE.ko.md#mcp로-에이전트-연결)을 참고한다.

`modes.json`을 직접 고쳐도 된다. 값을 목록 하나로만 쓰면 플러그인만 든 작업 그룹이 된다.

```json
{
  "dev": {
    "plugins": ["some-plugin@some-marketplace"],
    "skills": ["some-skill"],
    "instructions": "수정할 때마다 관련 테스트를 실행한다."
  },
  "video": ["video-tools@local"]
}
```

플러그인 이름은 플러그인 & 스킬 탭에 나온 이름과 `@마켓플레이스` 부분까지 같아야 한다.
스킬 이름은 스킬 폴더 이름이다. 파일을 저장하면 대시보드가 다음 새로고침 때 읽으므로
서버를 다시 시작할 필요는 없다.

## 여러 프로젝트와 세션

서버는 컴퓨터에 하나만 돌고 모든 프로젝트가 같이 쓴다. 터미널을 열고 닫아도 서버가 다시
시작되거나 포트가 바뀌지 않는다.

**플러그인 & 스킬**에서 **같은 저장소의 worktree**를 펼치면 다른 작업 폴더의 스킬 상태를
볼 수 있다. 스킬·디렉터리·worktree를 선택하고 미리보기로 경로를 확인한 뒤 없는 스킬을
추가한다. 기존 폴더, 끊어진 링크, 다른 원본을 가리키는 링크는 유지하고 상태를 표시한다.
스킬 파일만 공유하며 플러그인의 훅·에이전트·MCP·설정이나 작업 그룹의 플러그인 스위치는
옮기지 않는다. 하위 폴더의 구성을 이 기능으로 저장소 전체에 적용할 수는 없다.

**저장하고 새 worktree에 자동 적용**을 누르면 선택한 스킬 원본을 저장소의 기본 구성으로
저장한다. HUD 실행 중에는 15초마다 새 worktree를 확인하고 없는 링크만 추가한다.
자동 적용을 켜거나 기본 구성을 바꿔도 이미 있는 worktree는 바꾸지 않으므로, 필요한 것은
선택해서 수동 적용한다. worktree마다 기본 구성·자동 적용 제외·별도 구성을 고를 수 있다.
자동 적용을 꺼도 기존 링크는 유지된다. 원본 경로는 선택 당시의 경로로 고정한다.
원본을 옮기거나 지웠거나 플러그인 캐시 버전이 바뀌면 같은 이름의 다른 스킬로 교체하지 않고
원본을 사용할 수 없다고 표시한다. 삭제된 worktree는 적용할 수 없고 `/Volumes` 경로는
확인하지 않는다.

첫 세션이 백그라운드 확인보다 먼저 시작될 수 있다. 시작 전에 파일 적용을 마치려면 해당
checkout에서 `agent-hud worktrees apply`를 실행한다. 대시보드와 같은 HUD 데이터 위치를
사용해야 한다. 저장된 기본·별도 구성을 적용하고 제외 설정을 지키며, 에이전트를 시작하거나
재시작하지 않는다. `agent-hud worktrees`는 파일 상태만 출력한다.

파일 상태와 현재 세션의 사용 가능 목록은 따로 확인해야 한다.
[Codex](https://learn.chatgpt.com/docs/build-skills)는 스킬 변경을 자동 감지한다.
`/skills`에서 확인하고 반영되지 않을 때 재시작한다.
[Claude Code](https://code.claude.com/docs/en/skills#edit-a-skill-during-a-session)는
세션 시작 때 최상위 스킬 디렉터리가 없었다면 `/reload-skills`가 필요할 수 있다.
Claude Code 2.1.277 이상은 worktree에 자체 `.claude/skills`가 없으면 원본 checkout에서
스킬을 읽을 수 있다. 그 디렉터리를 만들면 대신 읽던 동작이 멈추므로, Codex에만 공유하려면
`.agents/skills`만 선택한다. 세션 동작은 공식 문서 기준이며 이 기능은 임시 Git worktree와 HTTP·브라우저 요청으로 검증했다. 실제 Codex·Claude 세션에서는 아직 확인하지 않았다.

## 단계 선언

```bash
agent-hud stage set STAGE --task "TASK" [--progress N]
```

에이전트가 지금 어느 단계(예: plan, implement, test, review)에서 무슨 작업을 하는지 알리는
명령이다. 맡긴 하위 에이전트를 기다리는 동안에도 `wait` 같은 단계로 선언해, 기다린 시간이 앞
단계의 작업 시간으로 보이지 않게 한다. 이 명령은 값만 검사한다. 통과하면 `stage: STAGE`를, 거부하면 오류를 출력하고
종료 코드 2로 끝나며, 아무것도 저장하지 않는다. 기록은 에이전트의 셸 명령을 보는
`PreToolUse` 훅이 한다. 활동 관측을 연결한 프로젝트의 Claude Code·Codex 세션이 대상이며
([연결 안내](docs/specs/2026-11-30-live-activity.md#connection)), 훅은 이 명령이 받아들이는
값만 기록한다.

다른 명령과 묶지 말고 따로 실행한다. 훅은 셸 명령 전체가 `agent-hud stage set STAGE --task "TASK"`
이거나 그 뒤에 `--progress N`만 붙은 경우에만 기록한다. `&&`, `;`, 파이프로 다른 명령과 잇거나
여러 줄로 쓰면 기록하지 않는다. 셸과 마찬가지로 인용하지 않은 단어가 `#`으로 시작하면 그 뒤는
주석으로 보고 무시한다.

- `STAGE`: 한 단어. 글자·숫자·`-`·`_`·`.` 1~20자.
- `TASK`: 문장이 아닌 짧은 제목. 글자·숫자·공백·`-_./:#()·,` 1~40자이고, 앞뒤에 공백이 없으며
  `.`, `?`, `!`, `다`, `요`로 끝나지 않아야 한다.
- `--progress N`: 지금 단계가 어디까지 왔는지를 0~100 정수로 적는다. 긴 단계에서 알 수 있을 때
  붙인다. 그 밖의 값이면 선언 전체를 거부한다. 같은 단계·작업을 다시 선언하면 새 단계를 만들지
  않고 진행률만 마지막 값으로 바꾼다. 작업이 다르면 단계 이름이 같아도 새 단계가 된다.

**워크트리** 탭이 세션마다 선언을 보여 준다. 목록의 단계 열은 최근 단계를 칩으로 보여 주고(앞쪽은
`+N`으로 접는다), 칩의 툴팁에 작업을, 지금 단계 옆에 그 단계가 이어진 시간을 쓴다. 도식은 단계마다
세션의 시간 흐름 위에 막대를 그린다. 첫 선언 전 시간은 글자 없는 점선 막대로 그리고 툴팁에
「선언 전」을 쓴다. 아무것도 선언하지 않은 세션은 그 막대에 상태를 쓴다. 도는 하위 에이전트는 세션
아래에 자기 줄을 가진다. 끝난 하위 에이전트는 목록과 도식 모두 「끝난 하위 에이전트 N개」 한 줄로
접는다. 접힌 동안 도식은 그 실행 구간을 부모 세션 줄 위에 반투명 상자로 보여 주고, 상자나 그 줄을
누르면 펼친다. 선택한 세션 아래의 기록은 단계마다 한 줄에 시간·단계·작업·읽은 것·도구 호출·하위
에이전트를 보여 준다. 첫 선언 전에 읽은 것·도구 호출·하위 에이전트가 있으면 그 구간은 기록에서
「선언 전」 줄이 된다. 진행률은
목록과 기록에서 지금 단계 칩의 배경을 N%까지 채우고 툴팁에 `N%`를 더한다. 도식의 지금 막대에는
툴팁에만 나온다. 지난 단계에는 진행률을 보이지 않는다.

에이전트에게 단계 선언을 요청하는 것은 훅이다. Claude Code의 `SessionStart`·`SubagentStart`·`UserPromptSubmit`
훅과 Codex의 `SessionStart`·`UserPromptSubmit` 훅이 에이전트의 맥락에 고정 요청 문구를 넣는다.
그 프로젝트에서 해당 에이전트의 관측이 켜져 있고 `agent-hud` 명령을 `PATH`에서 찾을 수 있을 때만
넣는다.

## 서비스 관리

설치 스크립트로 설치했다면:

```bash
launchctl list | grep agent-hud                               # 돌고 있는지 확인
launchctl kickstart -k gui/$(id -u)/com.agent-hud             # 재시작
launchctl bootout gui/$(id -u) ~/Library/LaunchAgents/com.agent-hud.plist  # 다음 로그인까지 중지
tail -f ~/.claude/tools/agent-hud/launchd.err.log             # 로그 보기
```

Homebrew로 설치했다면 `brew services restart agent-hud`, `brew services stop agent-hud`를
쓴다. 로그는 `$(brew --prefix)/var/log/agent-hud.err.log`에 있다. `agent-hud open`은
대시보드를 브라우저로 연다. 꺼져 있으면 먼저 띄운다.

Homebrew로 옮긴 뒤 예전 `com.agent-hud` 서비스 설정이 남아 있으면 대시보드가 경고와 끄는 명령을 보여 준다. HUD가 직접 끄지는 않는다.

대시보드는 늘 41717번 포트를 쓴다. 그래서 북마크와 앱으로 설치한 아이콘이 계속 맞는 주소를
연다. 다른 프로그램이 이미 그 포트를 쓰고 있으면 다른 번호로 옮기지 않고 포트가 빌 때까지 기다리며, 로그에 그렇게 남긴다.

세션 훅이 돌기 전에 `CLAUDE_HUD_DISABLE=1`을 설정해 두면 그 세션에서는 서버가 뜨지 않고
프로젝트도 등록되지 않는다. `groups`와 `apply` 명령도 아무것도 하지 않는다. 이미 돌고
있는 서버는 그대로 돈다.

## 앱처럼 열기

화면 위쪽의 **앱으로 설치**를 누르면 브라우저 테두리 없는 창이 따로 뜨고, 전용 아이콘도 생긴다.
Chrome과 Edge에서는 바로 설치된다. 이 기능이 없는 브라우저(Safari 포함)에서는 직접
설치하는 메뉴 위치를 알려준다(Safari, macOS Sonoma 이상: 파일 → Dock에 추가).

## 업데이트

대시보드는 하루에 한 번 GitHub Releases에서 새 버전이 있는지 확인하고, 있으면 화면 위쪽에
알려준다.

- **Homebrew로 설치했다면** 알림의 **지금 업데이트**를 누른다. 대시보드가 `brew update`와
  `brew upgrade agent-hud`를 실행하고 새 코드로 다시 뜬 뒤 화면이 새로고침된다. 터미널에서는
  `brew update && brew upgrade agent-hud && brew services restart agent-hud`.
- **클론해서 설치했다면** **AI에게 보낼 문장 복사**를 눌러 에이전트에 붙여넣거나, 클론한
  폴더에서 `git pull` 뒤에 `./install.sh`를 실행한다. 서비스는 `~/.claude/tools/agent-hud/`에
  복사해 둔 파일을 돌리므로 `git pull`만으로는 바뀌지 않는다. `./install.sh`가 새 파일을
  복사하고 서비스를 다시 켠다.

대시보드가 스스로 보내는 요청은 하루 한 번 하는 이 확인뿐이다. 업데이트를 내려받는 건
**지금 업데이트**를 눌렀을 때뿐이고, 내려받는 일은 Homebrew가 한다. Agent HUD는 이 컴퓨터의
설정 파일만 읽고 고치며, 계정이 없어도 된다.

## 한계

에이전트별로 되는 것과 안 되는 것, 에이전트가 HUD를 다룰 때의 규칙은 [docs/GUIDE.ko.md](docs/GUIDE.ko.md)에 있다.

- **macOS만 지원한다.** 설치 스크립트와 앱은 macOS용이다. Linux에서는 `server.py`를
  직접 실행하고 `systemd --user` 같은 서비스 관리 도구를 별도로 설정해야 한다.
  Finder 폴더 선택 같은 macOS 기능은 사용할 수 없다. Linux에서 프로젝트의 `.git` 폴더를
  지웠다가 같은 경로에 다시 만들면, Linux는 폴더 생성 시각을 알려 주지 않고 같은 inode를
  다시 쓰는 일이 많아 Agent HUD가 새 체크아웃임을 알아채지 못할 수 있다. 그러면 그
  프로젝트의 복구 안내는 나오지 않으며, 파일은 바뀌지 않는다.
  Windows는 아직 지원하지 않는다([#1](../../issues/1)).
- **플러그인을 켜고 끄면 다음 세션부터 적용된다.** Claude Code가 세션을 시작할 때
  플러그인 상태를 읽기 때문이다.
- **플러그인에 든 스킬 하나만 뺄 수는 없다.** `permissions.deny`에 넣으면 호출은
  막히지만 이름과 설명은 세션마다 그대로 들어가서 토큰이 줄지 않는다
  ([docs/ADR.md](docs/ADR.md) 10번). 플러그인을 통째로 꺼야 빠진다.

## 피드백과 기여

버그와 제안은 [Issues](../../issues)에 남긴다. 한국어로 써도 된다. 대시보드 아래쪽의
"피드백 보내기 ↗"를 누르면 버전이 미리 채워진 이슈 양식이 열린다. 클론한 폴더에서
직접 실행해 보거나, 검사를 돌리거나, 패널을 추가하려면 [CONTRIBUTING.md](CONTRIBUTING.md)를
본다. 설계를 어떻게 정했고 어떤 대안을 버렸는지는 [docs/ADR.md](docs/ADR.md)에 있다.

## 라이선스

MIT. [LICENSE](LICENSE) 참고.
