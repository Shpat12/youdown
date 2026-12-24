#!/usr/bin/env bash
# Builds ffmpeg + ffprobe for Android arm64 with the NDK (bionic), with MP3 (LAME) and Opus encoders.
# Output: $OUT/libffmpeg.so and $OUT/libffprobe.so (executables named like libraries so Android
# extracts them to the app's native library folder, the only place apps are allowed to run programs from).
set -euo pipefail

NDK="${ANDROID_NDK_HOME:-${ANDROID_NDK_LATEST_HOME:-}}"
OUT="${1:-$(pwd)/out}"
API=24
TARGET=aarch64-linux-android
FFMPEG_VERSION=7.1.1
LAME_VERSION=3.100
OPUS_VERSION=1.5.2

[ -d "$NDK" ] || { echo "Android NDK not found (set ANDROID_NDK_HOME)"; exit 1; }
TC="$NDK/toolchains/llvm/prebuilt/linux-x86_64"
export CC="$TC/bin/${TARGET}${API}-clang"
export CXX="$TC/bin/${TARGET}${API}-clang++"
export AR="$TC/bin/llvm-ar" RANLIB="$TC/bin/llvm-ranlib" STRIP="$TC/bin/llvm-strip" NM="$TC/bin/llvm-nm"
WORK="$(pwd)/ffbuild"
PREFIX="$WORK/prefix"
mkdir -p "$WORK" "$PREFIX" "$OUT"
cd "$WORK"

fetch() { [ -f "$2" ] || curl -fsSL --retry 5 -o "$2" "$1"; }

# --- LAME (mp3)
fetch "https://downloads.sourceforge.net/project/lame/lame/${LAME_VERSION}/lame-${LAME_VERSION}.tar.gz" lame.tar.gz
rm -rf lame && mkdir lame && tar -xzf lame.tar.gz -C lame --strip-components=1
(cd lame && ./configure --host=$TARGET --prefix="$PREFIX" --enable-static --disable-shared \
    --disable-frontend --disable-decoder --with-pic CFLAGS="-O2 -fPIC" >/dev/null && make -j"$(nproc)" >/dev/null && make install >/dev/null)

# --- Opus
fetch "https://downloads.xiph.org/releases/opus/opus-${OPUS_VERSION}.tar.gz" opus.tar.gz
rm -rf opus && mkdir opus && tar -xzf opus.tar.gz -C opus --strip-components=1
(cd opus && ./configure --host=$TARGET --prefix="$PREFIX" --enable-static --disable-shared --with-pic \
    --disable-doc --disable-extra-programs CFLAGS="-O2 -fPIC" >/dev/null && make -j"$(nproc)" >/dev/null && make install >/dev/null)

# --- FFmpeg
fetch "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz" ffmpeg.tar.xz
rm -rf ffmpeg && mkdir ffmpeg && tar -xJf ffmpeg.tar.xz -C ffmpeg --strip-components=1
cd ffmpeg
PKG_CONFIG_PATH="$PREFIX/lib/pkgconfig" ./configure \
    --prefix="$WORK/ffout" \
    --target-os=android --arch=aarch64 --cpu=armv8-a --enable-cross-compile \
    --cc="$CC" --cxx="$CXX" --ar="$AR" --ranlib="$RANLIB" --strip="$STRIP" --nm="$NM" \
    --sysroot="$TC/sysroot" --pkg-config=pkg-config --pkg-config-flags=--static \
    --extra-cflags="-I$PREFIX/include -O2 -fPIC" --extra-ldflags="-L$PREFIX/lib" --extra-libs="-lm" \
    --enable-gpl --enable-version3 --enable-static --disable-shared --enable-pic \
    --disable-autodetect --enable-zlib --enable-libmp3lame --enable-libopus \
    --disable-doc --disable-debug --disable-ffplay --enable-ffmpeg --enable-ffprobe \
    --disable-network --disable-devices --disable-vulkan
make -j"$(nproc)"
"$STRIP" ffmpeg ffprobe
cp ffmpeg "$OUT/libffmpeg.so"
cp ffprobe "$OUT/libffprobe.so"
ls -la "$OUT"
