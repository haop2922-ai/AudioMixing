#!/usr/bin/env bash
#
# ★ 2.50 手机 → 电脑 Opus 编码离线门禁 —— 一条命令复跑，不需要安卓设备/Gradle/联网。
#
#     bash android/tools/run_opus_send_test.sh
#
# 为什么值得存在：
#   · 开新 App 时音质暴跌，最可能的一环是 1.5 Mbit/s 的 PCM16 在 Wi-Fi 上被挤；
#   · 这条门禁用**仓库里的真代码**（OpusSoundEncoder + OpusPcmDecoder，原样编译）
#     编一段 1kHz 正弦再解回来：带宽、包长、频率、异常输入四项都必须对。
#
# 依赖：Gradle 缓存里的 concentus-1.0.2.jar（App 本来就用它解 Opus）。
# 环境变量：JAVAC / JAVA / CONCENTUS_JAR 可以强制指定。传 --keep 保留临时目录。

set -u

DIR="$(cd "$(dirname "$0")" && pwd)"
APP="$DIR/../app/src/main/java/com/audiomixing/app"

KEEP=0
[ "${1:-}" = "--keep" ] && KEEP=1

die() { echo "错误：$*" >&2; exit 2; }

[ -f "$APP/OpusSoundEncoder.java" ] || die "找不到 $APP/OpusSoundEncoder.java"
[ -f "$APP/OpusPcmDecoder.java" ] || die "找不到 $APP/OpusPcmDecoder.java"
[ -f "$DIR/OpusSendProbe.java" ] || die "找不到 $DIR/OpusSendProbe.java"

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

CONCENTUS="${CONCENTUS_JAR:-}"
if [ -z "$CONCENTUS" ]; then
    CONCENTUS="$(ls "$HOME"/.gradle/caches/modules-2/files-2.1/io.github.jaredmdobson/concentus/*/*/concentus-*.jar 2>/dev/null | head -n 1)"
fi
[ -n "$CONCENTUS" ] && [ -f "$CONCENTUS" ] || die "找不到 concentus jar，请设 CONCENTUS_JAR"

WORK="${TMPDIR:-/tmp}/am-opus-send-test.$$"
mkdir -p "$WORK/out" "$WORK/src/com/audiomixing/app" || die "建不了临时目录 $WORK"
cleanup() { [ "$KEEP" = 1 ] || rm -rf "$WORK"; }
trap cleanup EXIT

cp "$APP/OpusSoundEncoder.java" "$APP/OpusPcmDecoder.java" \
   "$APP/OpusFeed.java" "$APP/OpusPacketSink.java" "$APP/OpusPacketFrames.java" \
   "$WORK/src/com/audiomixing/app/"
cp "$DIR/OpusSendProbe.java" "$WORK/src/"

echo "被测代码：$APP/OpusSoundEncoder.java + OpusPcmDecoder.java（原样编译）"
echo "Concentus：$CONCENTUS"
echo "JDK      ：$JAVAC"
echo

if ! "$JAVAC" -encoding UTF-8 -cp "$CONCENTUS" -d "$WORK/out" $(find "$WORK/src" -name '*.java'); then
    die "编译失败（Concentus API 变了？）"
fi

"$JAVA" -Dfile.encoding=UTF-8 -Dsun.stdout.encoding=UTF-8 -Dsun.stderr.encoding=UTF-8 \
        -cp "$WORK/out:$CONCENTUS" OpusSendProbe
RC=$?

echo
if [ "$RC" -eq 0 ]; then
    echo "== 手机→电脑 Opus 编码离线门禁通过 =="
else
    echo "== 手机→电脑 Opus 编码离线门禁失败（退出码 $RC）=="
fi
exit "$RC"
