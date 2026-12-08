# Usage Tracker

Claude · Codex · Antigravity 사용량(5시간 / 주간 한도)을 macOS 메뉴바에서 확인하는 개인용 앱입니다.

---

## 빠른 시작

```bash
cd usage-tracker
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# 클릭 패널(SwiftUI). Xcode 또는 Command Line Tools 필요. 건너뛰면 기본 패널로 동작
./scripts/build-panel.sh
# macOS 알림용(한 번만, 이미 있으면 건너뜀)
/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' .venv/bin/Info.plist >/dev/null 2>&1 \
  || /usr/libexec/PlistBuddy -c 'Add :CFBundleIdentifier string "com.usage-tracker.menubar"' .venv/bin/Info.plist
usage-tracker
```

실행되면 **메뉴바 오른쪽**에 Claude → Codex → Antigravity 순서로 아이콘과 사용률이 나타납니다. 아이콘을 누르면 사용량 패널이 열리고, 메뉴바에 보일 서비스는 패널의 **설정**에서 고를 수 있습니다.

---

## 서비스별 설정

어느 서비스도 `.env`에 토큰을 넣을 필요가 없습니다. 하나가 로그인되지 않아도 나머지는 정상 동작합니다.

### Claude

| | |
| --- | --- |
| **필요한 것** | [Claude Code CLI](https://code.claude.com/docs/en/setup) + Claude Pro/Max 구독 |
| **인증 방식** | CLI 로그인 정보를 읽기만 함 (macOS 키체인 → `$CLAUDE_CONFIG_DIR/.credentials.json` → `~/.claude/.credentials.json`) |

```bash
claude auth login
```

- macOS에서 Claude Code는 인증 정보를 키체인 항목 `Claude Code-credentials`(계정 `$USER`)에 저장합니다. `CLAUDE_CONFIG_DIR`를 쓰면 항목 이름 끝에 그 경로의 해시가 붙습니다. 앱은 `/usr/bin/security find-generic-password`로 **읽기만** 하며(5초 제한) 키체인을 수정하거나 토큰을 갱신하지 않습니다.
- 처음 읽을 때 macOS가 키체인 접근 허용을 물을 수 있습니다. **항상 허용**을 누르세요. 거부하면 메뉴에 `키체인 접근 거부`가 표시됩니다.
- `인증 만료 (401)`가 나오면 터미널에서 `claude`를 한 번 실행하면 토큰이 갱신됩니다.
- **요금제**는 같은 인증 정보의 `subscriptionType`(Pro / Max / Team / Enterprise)과 `rateLimitTier`(Max 5x / 20x 구분)에서 읽습니다. 값이 없거나 모르는 요금제면 표시하지 않고, Max의 배수를 모르면 `Max`로만 표시합니다.
- 요금제는 **Claude Code가 저장해 둔 값**이라 바꾼 뒤에도 이전 요금제로 보일 수 있습니다(토큰이 갱신돼도 그대로일 수 있음). 이때는 `claude auth login`으로 다시 로그인하면 새 값으로 덮어씁니다(로그아웃은 필요 없음).

### Codex

| | |
| --- | --- |
| **필요한 것** | [Codex CLI](https://developers.openai.com/codex) + Codex 사용 가능한 ChatGPT 플랜 |
| **인증 방식** | CLI 로그인 (로컬 `codex app-server`로 조회) |

```bash
codex login
```

PATH에 `codex`가 없으면 로그인 셸(`$SHELL -lic`)에서 위치를 찾아 사용합니다.

### Antigravity

| | |
| --- | --- |
| **필요한 것** | Antigravity CLI(`agy`) + Antigravity 로그인 |
| **인증 방식** | CLI 로그인 (`agy usage --json`으로 조회, 읽기만 함) |

```bash
agy            # 처음 실행 시 로그인
agy usage      # 앱이 읽는 값과 같은 내용
```

- Antigravity 한도는 **모델 그룹별**입니다. 그래서 두 서비스로 나눠 보여줍니다.
  - **Antigravity Gemini** — Gemini 모델 그룹 (메뉴바 표시 `G`)
  - **Antigravity Claude·GPT** — Claude·GPT 모델 그룹 (메뉴바 표시 `CG`)
- 그룹마다 5시간·주간 한도의 **남은 비율**을 받아 사용률(100 − 남은 %)로 바꿔 보여줍니다.
- 아직 쓰지 않은 한도는 리셋 시각이 없을 수 있습니다(`리셋 시각 정보 없음`).
- `agy`는 PATH → `~/.local/bin/agy` → 로그인 셸 순서로 찾습니다.
- CLI를 한 번 실행할 때 두 그룹을 함께 읽고, 실행마다 몇 초가 걸려 기본 3분마다 조회합니다(`ANTIGRAVITY_POLL_INTERVAL_SECONDS`).
- 앱 아이콘은 `/Applications/Antigravity.app`이 있으면 그 아이콘, 없으면 번들 아이콘을 씁니다.
- `agy`가 설치되어 있지 않으면 메뉴바와 카드에서 Antigravity를 빼고 메뉴에 안내 한 줄만 보여줍니다(설치하면 자동으로 나타남). 못 찾은 결과는 30분 동안 기억하고, **지금 새로고침**을 누르면 바로 다시 찾습니다.
- Antigravity 조회는 따로 실행되어, `agy`가 느려도 Claude·Codex 값은 먼저 반영됩니다.

---

## 화면 읽는 법

### 메뉴바

```
[Claude] 24%  [Codex] 52%  [Antigravity] 30%  [Antigravity] 7%
```

- **메뉴바에 표시**(클릭 메뉴) 하위 메뉴에서 서비스별로 메뉴바 표시를 켜고 끕니다. 바로 적용되고 `~/Library/Application Support/usage-tracker/preferences.json`에 저장되어 다음 실행에도 유지됩니다. 메뉴바에서 숨겨도 클릭 메뉴의 카드·알림은 그대로입니다. 마지막 하나는 끌 수 없습니다(회색으로 표시).

- 숫자는 **5시간 한도 사용률**입니다. 주간 한도는 메뉴 카드에서 보고, 주간이 5시간보다 먼저 찰 것 같으면 메뉴에 경고 줄이 나옵니다. 주간 한도가 소진되면 메뉴바도 `⛔`로 바뀝니다.
- 평소에는 기본 글자색, **경고 임계값 이상은 주황**, **위험 임계값 이상은 빨강**.
- **흐린 숫자** = 최신 조회가 실패했거나 값이 오래됨(마지막 정상 값 표시 중).
- `…` 첫 조회 중 · `⚠` 정상 값이 한 번도 없고 조회 실패 · `—` 한도 데이터 없음.
- `⛔1:20` / `⛔35m` = 한도 소진, **다시 쓸 수 있을 때까지** 남은 시간(5시간·주간이 모두 소진이면 더 늦은 리셋 기준, 리셋 시각을 모르는 소진 한도가 있으면 시간 대신 그 한도의 퍼센트). 5시간 한도의 리셋 시각이 지나면 새 값을 받기 전까지 `—`로 표시합니다.
- 마우스를 올리면(툴팁) 메뉴바에 보이는 서비스의 요금제와 5시간/주간 사용·남은 비율과 상태를 문장으로 보여줍니다.

### 클릭 패널

메뉴바 아이콘을 **왼쪽 클릭**하면 패널이 열립니다(SwiftUI, 라이트·다크 모드 자동). **오른쪽 클릭**(또는 ⌃클릭)은 예전 기본 메뉴입니다.

- **머리줄**: **새로고침**(⌘R, 조회 중엔 아이콘이 돎), **설정**(⌘,). 마지막 확인 시각과 자동 갱신 주기는 아래 바닥줄에 있습니다.
- **요약**: 지금 가장 급한 한도 한 줄. 소진된 한도가 있으면 빨강, 경고 이상이면 주황, 모두 여유 있으면 초록.
- **카드**: 서비스 이름 아래에 로그인 계정을, 그 아래 5시간·주간 사용률을 막대로 나란히 보여줍니다(여유 있으면 강조색, 경고 이상 주황, 위험 이상 빨강). Antigravity는 Gemini·Claude·GPT 두 그룹을 카드 하나에 담습니다. 문제가 있으면 `조회 중` / `갱신 실패` / `오래됨` / `조회 실패` 배지가 붙습니다.
- **카드를 누르면 펼쳐집니다**: 정확한 리셋 시각과 메뉴바 표시 스위치가 나옵니다. 펼친 상태는 기억합니다.
- **계정**: 보여 주기만 하고 바꾸지 않습니다. 계정을 바꾸려면 각 CLI에서 직접 로그인하세요(위 서비스별 설명). 계정 이메일은 Claude `~/.claude.json`의 `oauthAccount.emailAddress`, Codex app-server의 `account/read`, Antigravity `~/.gemini/google_accounts.json`의 `active`에서 읽습니다.
- **설정 화면**: 메뉴바에 보일 서비스, 테스트 알림, 갱신 주기·알림 기준.
- 패널을 열 때 막대가 차오르고, 값이 바뀌면 숫자가 부드럽게 바뀝니다.
- `scripts/build-panel.sh`로 빌드한 `libUsagePanel.dylib`이 없거나 읽지 못하면 PyObjC로 그린 기본 패널을 씁니다(`USAGE_TRACKER_NATIVE_PANEL=0`으로 일부러 끌 수도 있음).

- 리셋까지 남은 시간은 메뉴를 다시 그릴 때마다 **현재 시각 기준**으로 계산합니다.
- 한도를 다 쓰면 `주간 한도 소진 · N 후 다시 사용 가능`처럼 강조합니다. 둘 다 소진이면 `5시간·주간 한도 소진`과 더 늦은 리셋까지 남은 시간을, 시각을 모르면 `재사용 시각 알 수 없음`을 보여줍니다. 또 주간 사용률이 5시간보다 높고 경고 임계값을 넘으면 `주간 한도가 먼저 소진될 수 있습니다`를 표시합니다.
- 퍼센트는 **소수점을 내림**해 보여줍니다(99.6% → 99%). 그래서 `100%`는 실제 소진, `80%`는 실제로 경고 임계값에 닿았을 때만 나옵니다.
- Codex 한도는 응답의 기간(300분 = 5시간, 10080분 = 주간, 각각 ±5% 허용)으로 구분합니다. 기간 정보가 없을 때만 순서로 추정하고, 없는 한도는 `한도 데이터 없음`으로 남깁니다.
- 한 서비스의 값을 그릴 수 없으면 그 서비스만 텍스트 줄(`표시 오류`)로 바뀌고 다른 카드는 그대로 남습니다.
- 메뉴를 연 채 조회가 끝나면 새로고침 항목은 바로 돌아오고, 카드 내용은 메뉴를 닫았다 열 때 바뀝니다.
- 조회가 90초 넘게 끝나지 않으면 멈춘 서비스를 `갱신 시간 초과`로 표시하고 다음 조회를 허용합니다. 잠자기에서 깨어나면 5초 뒤에 조회합니다.
- 조회는 백그라운드에서 실행되고, 진행 중에는 새로고침 항목이 `새로고침 중…`으로 바뀝니다. 자동·수동 조회가 겹치면 중복 실행하지 않습니다.

### 알림

macOS 알림 센터로 보내고, 실패하면 `osascript`로 대신 보냅니다. 둘 다 안 되면 메뉴에 `알림 사용 불가`가 표시됩니다. 메뉴의 **알림 테스트**로 확인할 수 있습니다. 알림 센터를 쓰려면 위 빠른 시작의 `Info.plist` 명령이 필요합니다(`install-autostart.sh`가 자동으로 처리).

5시간·주간 한도 각각에 대해 경고·위험 임계값과 100%를 넘을 때 **같은 리셋 기간에 한 번만** 알립니다. 리셋되어 새 기간이 시작되면 다시 알릴 수 있고, 소진됐던 한도가 리셋되면 `다시 사용 가능`을 한 번 알립니다(다른 한도도 소진 중이면 마지막 한도가 풀릴 때까지 미룹니다). 소진 알림의 시각도 실제로 다시 쓸 수 있는 시각입니다. 리셋 시각이 응답에서 잠깐 빠졌다 돌아와도 같은 기간으로 봅니다. 조회 실패나 이전 값으로는 알리지 않으며, 앱을 켰을 때 이미 넘어 있던 임계값은 다시 알리지 않습니다.

---

## 설정 (`.env`, 모두 선택)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `POLL_INTERVAL_SECONDS` | `60` | 자동 갱신 주기(초, 15~3600으로 보정) |
| `CLAUDE_POLL_INTERVAL_SECONDS` | `300` | Claude 조회 주기(초, 60~3600으로 보정). Claude 사용량 API는 속도 제한이 빡빡해 따로 길게 둡니다. 429를 받으면 간격을 두 배씩 늘려 최대 30분까지 기다리고, 수동 새로고침도 그동안은 Claude를 조회하지 않습니다 |
| `ANTIGRAVITY_POLL_INTERVAL_SECONDS` | `180` | Antigravity 조회 주기(초, 60~3600으로 보정). `agy`가 실행마다 몇 초 걸려 길게 둡니다. 수동 새로고침은 바로 조회합니다 |
| `ALERT_THRESHOLD_WARN` | `80` | 경고 임계값(%) — 알림 + 주황색 |
| `ALERT_THRESHOLD_CRITICAL` | `90` | 위험 임계값(%) — 알림 + 빨간색 |

값이 잘못되면(숫자 아님, 경고 ≥ 위험 등) 앱이 멈추지 않고 기본값을 쓰며, **설정 안내…**에 경고를 보여줍니다. 바꾼 뒤에는 앱을 다시 실행하세요.

---

## 실행 / 종료

```bash
source .venv/bin/activate
usage-tracker            # 또는 python -m usage_tracker.main
```

메뉴의 **종료**(⌘Q) 또는 터미널에서 `Ctrl+C`. 코드를 수정했다면 실행 중인 앱을 종료 후 다시 실행하세요.

## 문제 해결

| 증상 | 해결 |
| --- | --- |
| 메뉴바에 아이콘 없음 | 메뉴바 공간 확인, 터미널 오류 확인 |
| Claude `로그인 필요` | Pro/Max 구독 확인, `claude auth login` |
| Claude `인증 만료 (401)` | 터미널에서 `claude`를 한 번 실행(토큰 갱신) |
| Claude 요금제가 예전 값 | `claude auth login`으로 다시 로그인 |
| Claude `키체인 접근 거부` | 키체인 허용 창에서 **항상 허용** 후 새로고침 |
| `⚠ 알림 사용 불가` | 빠른 시작의 `Info.plist` 명령 실행 후 앱 재시작 |
| Codex `인증 필요` | `codex login` 재실행 |
| Codex `codex CLI가 설치되지 않았습니다` | Codex CLI 설치 확인 |
| Antigravity `로그인 필요` | 터미널에서 `agy`를 실행해 로그인 |
| Antigravity `Antigravity CLI(agy)가 설치되지 않았습니다` | `agy` 설치 확인(`~/.local/bin/agy`) |
| 메뉴바에 서비스가 안 보임 | 메뉴의 **메뉴바에 표시**에서 체크 확인 |
| 자동 시작 실패 | `tail ~/Library/Logs/usage-tracker/stderr.log` |

## Mac 로그인 시 자동 시작

```bash
chmod +x scripts/install-autostart.sh scripts/uninstall-autostart.sh
./scripts/install-autostart.sh    # 등록
./scripts/uninstall-autostart.sh  # 해제
```

로그: `~/Library/Logs/usage-tracker/`

## 테스트

```bash
.venv/bin/pytest -v
```

테스트 중에는 `tests/conftest.py`가 실제 인증 파일·`.env`·키체인·자식 프로세스·네트워크·알림을 막고, mock이 빠져 접근을 시도한 테스트를 실패시킵니다.

## 알려진 제한

- Claude 요금제는 로그인 정보에 저장된 값이며 실시간 구독 상태가 아닙니다.
- Claude usage API는 비공식 엔드포인트입니다. Claude 한도는 웹·앱·CLI 전체가 공유됩니다.
- Codex의 5시간·주간이 아닌 기간(예: 30일)의 한도는 표시하지 않습니다. 그런 한도만 있으면 `한도 데이터 없음` 오류로 보입니다.
- Codex는 로컬 `codex app-server` JSON-RPC를 사용합니다.
- Antigravity는 `agy usage --json` 출력(비공식 형식)을 읽습니다. 요금제는 표시하지 않습니다.
