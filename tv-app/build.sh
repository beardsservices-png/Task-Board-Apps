#!/usr/bin/env bash
# Build the BHS Board Android TV app (static/apps/BHSBoard.apk) with the plain Android build
# tools: no Gradle, no Android Studio, nothing downloaded at build time.
#
# Needs: a JDK (17+) and an Android SDK with one platform and build-tools, e.g.
#   sdkmanager "platforms;android-35" "build-tools;35.0.0"
# ANDROID_HOME points at the SDK (default ~/android-sdk).
#
# Signing: BOARD_KEYSTORE (+ BOARD_KEYSTORE_PASSWORD) or BOARD_KEYSTORE_B64 signs with the kept key,
# so a new version installs over the old one. Without it a throwaway key is made, and the old app
# has to be removed first (the installer does that), which signs the TV out once.
# Never commit a keystore: this repo is public.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${ANDROID_HOME:-$HOME/android-sdk}"
PLATFORM="$(ls -d "$SDK"/platforms/android-* | sort -V | tail -1)"
TOOLS="$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)"
JAR="$PLATFORM/android.jar"
OUT="${1:-$HERE/../static/apps/BHSBoard.apk}"
W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT

echo "platform: $(basename "$PLATFORM")  build-tools: $(basename "$TOOLS")"

# 1. resources + manifest -> unsigned apk shell, and R.java
"$TOOLS/aapt2" compile --dir "$HERE/res" -o "$W/res.zip"
mkdir -p "$W/gen" "$W/classes" "$W/dex"
"$TOOLS/aapt2" link -I "$JAR" --manifest "$HERE/AndroidManifest.xml" \
  --java "$W/gen" -o "$W/app.apk" "$W/res.zip"

# 2. Java -> classes -> dex (d8 also turns the lambdas into plain classes)
javac -nowarn -Xlint:-options -source 8 -target 8 -encoding UTF-8 -bootclasspath "$JAR" \
  -d "$W/classes" $(find "$HERE/src" "$W/gen" -name '*.java')
"$TOOLS/d8" --release --min-api 21 --lib "$JAR" --output "$W/dex" $(find "$W/classes" -name '*.class')
(cd "$W/dex" && zip -q -X "$W/app.apk" classes.dex)

# 3. align + sign
"$TOOLS/zipalign" -p -f 4 "$W/app.apk" "$W/aligned.apk"
KS="${BOARD_KEYSTORE:-}"
# The kept key lives in Railway (Taskboard service variables), never in this public repo:
# BOARD_KEYSTORE_B64 = the .p12, base64.
if [ -z "$KS" ] && [ -n "${BOARD_KEYSTORE_B64:-}" ]; then KS="$W/kept.p12"; printf %s "$BOARD_KEYSTORE_B64" | base64 -d > "$KS"; fi
PASS="${BOARD_KEYSTORE_PASSWORD:-}"
if [ -z "$KS" ]; then
  KS="$W/throwaway.p12"; PASS="board-$RANDOM$RANDOM"
  keytool -genkeypair -keystore "$KS" -storetype PKCS12 -storepass "$PASS" -keypass "$PASS" \
    -alias board -keyalg RSA -keysize 2048 -validity 10000 \
    -dname "CN=BHS Board" >/dev/null 2>&1
  echo "signed with a throwaway key (set BOARD_KEYSTORE to keep one key across builds)"
fi
mkdir -p "$(dirname "$OUT")"
"$TOOLS/apksigner" sign --ks "$KS" --ks-pass "pass:$PASS" --ks-key-alias board --out "$OUT" "$W/aligned.apk"
rm -f "$OUT.idsig"
"$TOOLS/apksigner" verify "$OUT"
echo "built: $OUT ($(wc -c < "$OUT") bytes)"
