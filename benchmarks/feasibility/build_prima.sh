#!/bin/sh
# Linux CPU comparator. Downloads public source only and keeps builds under .local.
set -eu
bench="$(cd "$(dirname "$0")" && pwd)"
lab="$bench/.local"
mode=${1:-manual}
case "$mode" in
  manual|scheduler) ;;
  *) echo "Use manual or scheduler" >&2; exit 2 ;;
esac
mkdir -p "$lab/src" "$lab/deps/lib" "$lab/bin/$mode"
checkout() {
  name="$1"
  url="$2"
  revision="$3"
  target="$lab/src/$name"
  if [ ! -d "$target/.git" ]; then
    git init -q "$target"
    git -C "$target" fetch --depth 1 "$url" "$revision"
    git -C "$target" checkout -q --detach FETCH_HEAD
  fi
  test "$(git -C "$target" rev-parse HEAD)" = "$revision"
}
checkout prima https://github.com/OpenCPIL/prima.cpp.git 288df6a2cc2120387e12d6f40798f30cc525c9ea
checkout libzmq https://github.com/zeromq/libzmq.git 622fc6dde99ee172ebaa9c8628d85a7a1995a21d
checkout cppzmq https://github.com/zeromq/cppzmq.git c94c20743ed7d4aa37835a5c46567ab0790d4acc
zmq="$(ldconfig -p | awk '$1 == "libzmq.so.5" && !path {path=$NF} END {print path}')"
if [ -z "$zmq" ] || [ ! -f "$zmq" ]; then
  echo "Install the distribution's ZeroMQ 4 runtime before using this Linux builder." >&2
  exit 1
fi
ln -sf "$zmq" "$lab/deps/lib/libzmq.so"
includes="-I$lab/src/libzmq/include -I$lab/src/cppzmq"
libs="-L$lab/deps/lib"
if [ "$mode" = scheduler ]; then
  checkout HiGHS https://github.com/ERGO-Code/HiGHS.git 66f735e60ce4d4835edaa05a35f2bd4048969c54
  cmake -S "$lab/src/HiGHS" -B "$lab/build-highs" -G Ninja -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$lab/deps" -DBUILD_TESTING=OFF -DBUILD_EXAMPLES=OFF -DFAST_BUILD=ON
  cmake --build "$lab/build-highs" --parallel 3
  cmake --install "$lab/build-highs"
  checkout fio https://github.com/axboe/fio.git a6e474c9e896e4ba1eb40066a03402afb040710a
  (cd "$lab/src/fio" && ./configure && make -j3 fio)
  cp "$lab/src/fio/fio" "$lab/bin/$mode/"
  # Recompile only files that branch on USE_HIGHS and reuse release objects.
  make -C "$lab/src/prima" -j3 -W common/common.cpp USE_HIGHS=1 \
    HIGHS_CPPFLAGS="-isystem $lab/deps/include/highs" \
    HIGHS_LDFLAGS="-L$lab/deps/lib -Wl,-rpath,$lab/deps/lib -lhighs" \
    CPPFLAGS="$includes" LDFLAGS="$libs" llama-cli llama-server
else
  make -C "$lab/src/prima" -j3 -W common/common.cpp CPPFLAGS="$includes" LDFLAGS="$libs" llama-cli llama-server
fi
cp "$lab/src/prima/llama-cli" "$lab/src/prima/llama-server" "$lab/bin/$mode/"
