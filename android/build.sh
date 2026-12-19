#!/usr/bin/env bash
# Builds a signed release APK of the Bless Market app with the plain Android SDK tools
# (no Gradle). Output: android/build/BlessMarket.apk
#
# Needs: JDK 17+ (java/javac/keytool), Android SDK build-tools and a platform.
# The signing key is created on the first run in android/keystore/ - KEEP IT SAFE:
# every later update of the app must be signed with the same key.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$LOCALAPPDATA/Android/Sdk}}"
BT="$(ls -d "$SDK"/build-tools/* | sort -V | tail -1)"
PLATFORM="$(ls -d "$SDK"/platforms/* | sort -V | tail -1)"
ANDROID_JAR="$PLATFORM/android.jar"
JDK_BIN="${JDK_BIN:-$(dirname "$(command -v javac)")}"
EXE=""; BAT=""
case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) EXE=".exe"; BAT=".bat";; esac

OUT="$HERE/build"
KS_DIR="$HERE/keystore"
KS="$KS_DIR/release.jks"
KS_PROPS="$KS_DIR/keystore.properties"

echo "build-tools: $BT"
echo "platform:    $PLATFORM"
rm -rf "$OUT"; mkdir -p "$OUT"/{compiled,gen,classes,dex}

echo "== icons"
python "$HERE/make_icons.py"

echo "== resources"
"$BT/aapt2$EXE" compile --dir "$HERE/res" -o "$OUT/compiled/res.zip"
"$BT/aapt2$EXE" link -o "$OUT/unsigned.apk" -I "$ANDROID_JAR" \
    --manifest "$HERE/AndroidManifest.xml" --java "$OUT/gen" \
    --min-sdk-version 24 --target-sdk-version 36 \
    "$OUT/compiled/res.zip"

echo "== java"
"$JDK_BIN/javac" -source 11 -target 11 -nowarn -Xlint:-options -encoding UTF-8 \
    -classpath "$ANDROID_JAR" -d "$OUT/classes" \
    $(find "$HERE/src" "$OUT/gen" -name '*.java')

echo "== dex"
"$BT/d8$BAT" --release --min-api 24 --lib "$ANDROID_JAR" --output "$OUT/dex" \
    $(find "$OUT/classes" -name '*.class')
(cd "$OUT/dex" && "$JDK_BIN/jar" uf "$OUT/unsigned.apk" classes.dex)

echo "== align"
"$BT/zipalign$EXE" -f -p 4 "$OUT/unsigned.apk" "$OUT/aligned.apk"

echo "== sign"
if [ ! -f "$KS" ]; then
    mkdir -p "$KS_DIR"
    PASS="$(python -c 'import secrets; print(secrets.token_urlsafe(18))')"
    "$JDK_BIN/keytool" -genkeypair -keystore "$KS" -alias blessmarket -keyalg RSA -keysize 4096 \
        -validity 10000 -storepass "$PASS" -keypass "$PASS" -dname "CN=Bless Market, C=GH"
    printf 'storePassword=%s\nkeyAlias=blessmarket\n' "$PASS" > "$KS_PROPS"
    echo "Created signing key $KS (password in $KS_PROPS)"
fi
PASS="$(sed -n 's/^storePassword=//p' "$KS_PROPS" | tr -d '\r')"
"$BT/apksigner$BAT" sign --ks "$KS" --ks-key-alias blessmarket \
    --ks-pass "pass:$PASS" --key-pass "pass:$PASS" \
    --out "$OUT/BlessMarket.apk" "$OUT/aligned.apk"
"$BT/apksigner$BAT" verify --print-certs "$OUT/BlessMarket.apk" | head -3

rm -f "$OUT/unsigned.apk" "$OUT/aligned.apk" "$OUT/BlessMarket.apk.idsig"
echo "== done: $OUT/BlessMarket.apk"
