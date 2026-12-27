#!/usr/bin/env bash
#
# ★ 2026-12-26：多网络出口选择（NetPick）纯 JVM 离线测试。
# 被测的是 NetPick.java 本体（纯 Java，零桩编译），不需要安卓设备 / Gradle / 联网。
#
#     bash android/tools/run_netpick_test.sh

set -u

DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$DIR/../app/src/main/java/com/audiomixing/app"
TEST="$DIR/../app/src/test/java/com/audiomixing/app"

die() { echo "错误：$*" >&2; exit 2; }

[ -f "$APP/NetPick.java" ] || die "找不到 $APP/NetPick.java"
[ -f "$TEST/NetPickTest.java" ] || die "找不到 $TEST/NetPickTest.java"

JAVAC="${JAVAC:-}"
JAVA="${JAVA:-}"
if [ -z "$JAVAC" ]; then
    if [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/javac" ]; then
        JAVAC="$JAVA_HOME/bin/javac"
    elif [ -x "C:/Program Files/Java/jdk-17/bin/javac" ]; then
        JAVAC="C:/Program Files/Java/jdk-17/bin/javac"
    else
        JAVAC="$(command -v javac || true)"
    fi
fi
[ -n "$JAVAC" ] || die "找不到 javac，请设 JAVA_HOME 或 JAVAC"
[ -n "$JAVA" ] || JAVA="${JAVAC%/javac}/java"
[ -x "$JAVA" ] || JAVA="$(command -v java || true)"
[ -n "$JAVA" ] || die "找不到 java，请设 JAVA_HOME"

WORK="${TMPDIR:-/tmp}/am-netpick-test.$$"
mkdir -p "$WORK/out" "$WORK/src/com/audiomixing/app" || die "建不了临时目录 $WORK"
cleanup() { rm -rf "$WORK"; }
trap cleanup EXIT

cp "$APP/NetPick.java" "$TEST/NetPickTest.java" "$WORK/src/com/audiomixing/app/"
echo "被测代码：$APP/NetPick.java（纯 Java）"
echo
if ! "$JAVAC" -encoding UTF-8 -d "$WORK/out" \
        "$WORK/src/com/audiomixing/app/NetPick.java" \
        "$WORK/src/com/audiomixing/app/NetPickTest.java"; then
    die "编译失败"
fi
"$JAVA" -Dfile.encoding=UTF-8 -cp "$WORK/out" com.audiomixing.app.NetPickTest
