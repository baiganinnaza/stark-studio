#!/usr/bin/env bash
# Сборка Stark для Rokid: тесты ядра + APK в player/rokid/dist/stark-rokid-<версия>.apk.
# JDK: $JAVA_HOME или встроенный в Android Studio (jbr). SDK: $ANDROID_HOME или ~/Android/Sdk.
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${JAVA_HOME:-}" ]; then
  for j in "$HOME/Applications/android-studio/jbr" "$HOME/android-studio/jbr" /opt/android-studio/jbr \
           "/Applications/Android Studio.app/Contents/jbr/Contents/Home" "$HOME/.cache/stark-build/jdk21"; do
    [ -x "$j/bin/javac" ] && { export JAVA_HOME="$j"; break; }
  done
fi
[ -n "${JAVA_HOME:-}" ] || { echo "Не найден JDK: укажите JAVA_HOME (подойдёт jbr из Android Studio)"; exit 1; }

SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Android/Sdk}}"
[ -d "$SDK/platforms" ] || { echo "Не найден Android SDK: укажите ANDROID_HOME"; exit 1; }
[ -f local.properties ] || echo "sdk.dir=$SDK" > local.properties

./gradlew --no-daemon -q :app:testDebugUnitTest :app:assembleRelease

VER=$(sed -n 's/.*versionName = "\(.*\)".*/\1/p' app/build.gradle.kts)
mkdir -p dist marker
cp app/build/outputs/apk/release/app-release.apk "dist/stark-rokid-$VER.apk"
echo "dist/stark-rokid-$VER.apk"

# лист A4 с QR-меткой для режима «на листе» (SVG пишет тест MarkerTest; PDF — если есть rsvg-convert)
if [ -f app/build/marker/stark-a4.svg ]; then
  cp app/build/marker/stark-a4.svg marker/stark-a4.svg
  if command -v rsvg-convert >/dev/null; then
    rsvg-convert -f pdf -o marker/stark-a4.pdf marker/stark-a4.svg && echo "marker/stark-a4.pdf"
  fi
fi
