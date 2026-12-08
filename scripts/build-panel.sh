#!/bin/bash
# SwiftUI 패널(native/UsagePanel)을 빌드해 src/usage_tracker/native/libUsagePanel.dylib로 복사한다.
# 빌드에는 Xcode(또는 Command Line Tools)의 swift가 필요하다. 없으면 앱은 기본 패널을 쓴다.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PACKAGE_DIR="${PROJECT_DIR}/native/UsagePanel"
TARGET_DIR="${PROJECT_DIR}/src/usage_tracker/native"

if ! command -v swift >/dev/null 2>&1; then
  echo "swift를 찾을 수 없습니다. Xcode 또는 'xcode-select --install'로 설치하세요."
  exit 1
fi

swift build -c release --package-path "${PACKAGE_DIR}"
mkdir -p "${TARGET_DIR}"
# 실행 중인 앱이 읽고 있는 파일을 덮어쓰지 않게 새 파일로 바꿔 넣는다.
cp "${PACKAGE_DIR}/.build/release/libUsagePanel.dylib" "${TARGET_DIR}/libUsagePanel.dylib.tmp"
codesign --force --sign - "${TARGET_DIR}/libUsagePanel.dylib.tmp" >/dev/null 2>&1 || true
mv -f "${TARGET_DIR}/libUsagePanel.dylib.tmp" "${TARGET_DIR}/libUsagePanel.dylib"
echo "✓ SwiftUI 패널 빌드: ${TARGET_DIR}/libUsagePanel.dylib"
echo "  앱 재시작: launchctl kickstart -k gui/\$(id -u)/com.usage-tracker.menubar"
