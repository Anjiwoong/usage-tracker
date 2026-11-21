# Usage Tracker

Claude · Codex 사용량(5시간 / 주간 한도)을 macOS 메뉴바에서 확인하는 개인용 앱입니다.

---

## 빠른 시작

```bash
cd usage-tracker
python3.12 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
# macOS 알림용(한 번만, 이미 있으면 건너뜀)
/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' .venv/bin/Info.plist >/dev/null 2>&1 \
  || /usr/libexec/PlistBuddy -c 'Add :CFBundleIdentifier string "com.usage-tracker.menubar"' .venv/bin/Info.plist
usage-tracker
```

실행되면 **메뉴바 오른쪽**에 Claude → Codex 순서로 아이콘과 사용률이 나타납니다.

---

## 서비스별 설정

두 서비스 모두 `.env`에 토큰을 넣을 필요가 없습니다. 한쪽이 로그인되지 않아도 다른 쪽은 정상 동작합니다.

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

### Codex

| | |
| --- | --- |
| **필요한 것** | [Codex CLI](https://developers.openai.com/codex) + Codex 사용 가능한 ChatGPT 플랜 |
| **인증 방식** | CLI 로그인 (로컬 `codex app-server`로 조회) |

```bash
codex login
```

PATH에 `codex`가 없으면 로그인 셸(`$SHELL -lic`)에서 위치를 찾아 사용합니다.

---

## 화면 읽는 법

### 메뉴바

```
[Claude] 41%  [Codex] 52%
```

- 숫자는 **5시간·주간 한도 중 더 높은 사용률**입니다. 주간 한도가 먼저 차는 경우도 바로 보입니다.
- 평소에는 기본 글자색, **경고 임계값 이상은 주황**, **위험 임계값 이상은 빨강**.
- **흐린 숫자** = 최신 조회가 실패했거나 값이 오래됨(마지막 정상 값 표시 중).
- `…` 첫 조회 중 · `⚠` 정상 값이 한 번도 없고 조회 실패 · `—` 한도 데이터 없음.
- `⛔1:20` / `⛔35m` = 한도 소진, 리셋까지 남은 시간. 리셋 시각이 지난 한도는 새 값을 받기 전까지 집계에서 뺍니다.
- 마우스를 올리면(툴팁) 서비스별 5시간/주간 사용·남은 비율과 상태를 문장으로 보여줍니다.

### 클릭 메뉴

서비스마다 카드 하나로 보여줍니다(라이트·다크 모드 자동).

- **머리줄**: 서비스 아이콘·이름·플랜. 문제가 있으면 오른쪽에 `조회 중` / `갱신 실패` / `오래됨` / `조회 실패` 배지.
- **5시간 / 주간**: 오른쪽에 `NN% 사용`, 그 아래 둥근 진행 막대(경고 이상 주황, 위험 이상 빨강), 맨 아래 `리셋까지 남은 시간 · 리셋 시각`과 `NN% 남음`.
- **안내 줄**: 한도 소진·주간 한도 먼저 소진 경고, 오류 내용, 마지막 정상 조회 시각.
- 맨 아래: 마지막 확인 시각, **지금 새로고침**(⌘R), **알림 테스트**, **설정 안내…**(⌘,), **종료**(⌘Q).

- 리셋까지 남은 시간은 메뉴를 다시 그릴 때마다 **현재 시각 기준**으로 계산합니다.
- 한도를 다 쓰면 `주간 한도 소진 · N 후 다시 사용 가능`처럼 강조하고, 주간 사용률이 5시간보다 높고 경고 임계값을 넘으면 `주간 한도가 먼저 소진될 수 있습니다`를 표시합니다.
- 조회가 90초 넘게 끝나지 않으면 멈춘 서비스를 `갱신 시간 초과`로 표시하고 다음 조회를 허용합니다. 잠자기에서 깨어나면 5초 뒤에 조회합니다.
- 조회는 백그라운드에서 실행되고, 진행 중에는 새로고침 항목이 `새로고침 중…`으로 바뀝니다. 자동·수동 조회가 겹치면 중복 실행하지 않습니다.

### 알림

macOS 알림 센터로 보내고, 실패하면 `osascript`로 대신 보냅니다. 둘 다 안 되면 메뉴에 `알림 사용 불가`가 표시됩니다. 메뉴의 **알림 테스트**로 확인할 수 있습니다. 알림 센터를 쓰려면 위 빠른 시작의 `Info.plist` 명령이 필요합니다(`install-autostart.sh`가 자동으로 처리).

5시간·주간 한도 각각에 대해 경고·위험 임계값과 100%를 넘을 때 **같은 리셋 기간에 한 번만** 알립니다. 리셋되어 새 기간이 시작되면 다시 알릴 수 있고, 소진됐던 한도가 리셋되면 `다시 사용 가능`을 한 번 알립니다. 조회 실패나 이전 값으로는 알리지 않으며, 앱을 켰을 때 이미 넘어 있던 임계값은 다시 알리지 않습니다.

---

## 설정 (`.env`, 모두 선택)

| 변수 | 기본값 | 설명 |
| --- | --- | --- |
| `POLL_INTERVAL_SECONDS` | `60` | 자동 갱신 주기(초, 15~3600으로 보정) |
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
| Claude `키체인 접근 거부` | 키체인 허용 창에서 **항상 허용** 후 새로고침 |
| `⚠ 알림 사용 불가` | 빠른 시작의 `Info.plist` 명령 실행 후 앱 재시작 |
| Codex `인증 필요` | `codex login` 재실행 |
| Codex `codex CLI가 설치되지 않았습니다` | Codex CLI 설치 확인 |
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

## 알려진 제한

- Claude usage API는 비공식 엔드포인트입니다. Claude 한도는 웹·앱·CLI 전체가 공유됩니다.
- Codex는 로컬 `codex app-server` JSON-RPC를 사용합니다.
