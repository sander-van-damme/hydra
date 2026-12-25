#!/bin/sh
# Linux. Build a disposable network without a default route.
set -eu
mode="$1"
shift
case "$mode" in
  loopback|veth) unshare_args="-Urn" ;;
  veth-user) unshare_args="--map-current-user --keep-caps --net" ;;
  *) echo "Use loopback, veth or veth-user followed by the command to run" >&2; exit 2 ;;
esac
exec unshare $unshare_args sh -eu -c '
  mode="$1"
  shift
  ip link set lo up
  if [ "$mode" != loopback ]; then
    ip link add hydra-a type veth peer name hydra-b
    ip addr add 10.77.0.1/24 dev hydra-a
    ip addr add 10.77.0.2/24 dev hydra-b
    ip link set hydra-a up
    ip link set hydra-b up
  fi
  test -z "$(ip route show default)"
  test -z "$(ip -6 route show default)"
  export SKIPPY_ANALYTICS=0 MESH_LLM_ANALYTICS=0 HF_HUB_OFFLINE=1 DO_NOT_TRACK=1
  export NO_PROXY="127.0.0.1,localhost,10.77.0.1,10.77.0.2${NO_PROXY:+,$NO_PROXY}"
  export no_proxy="$NO_PROXY"
  if [ "$mode" = veth-user ]; then
    exec setpriv --ambient-caps=-all --inh-caps=-all "$@"
  fi
  exec "$@"
' hydra-isolated "$mode" "$@"
