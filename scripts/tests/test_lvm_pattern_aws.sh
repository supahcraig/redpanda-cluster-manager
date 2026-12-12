#!/usr/bin/env bash
# The AWS storage driver's device pattern must match each instance-store disk exactly once and nothing else.
# EC2 gives one disk three names under /dev/disk/by-id; csi-driver-lvm passes every match to one vgcreate,
# which fails when the same disk is named more than once. The names below were read from real m7gd.2xlarge
# nodes (2026-12-12); the two-disk node follows the same scheme.
set -euo pipefail
cd "$(dirname "$0")/../.."
pattern="$(awk '/variable "lvm_device_pattern"/{f=1} f && /default/{print; exit}' terraform/aws/platform/variables.tf \
  | sed 's/.*= *"\(.*\)"/\1/')"
[ -n "$pattern" ] || { echo "FAIL: no default for lvm_device_pattern"; exit 1; }

fail=0
check() { # name, expected matches (space separated, sorted), then the links on the node
  local name="$1" want="$2"; shift 2
  local dir; dir="$(mktemp -d)"
  for link in "$@"; do : > "$dir/$link"; done
  local got="" p
  IFS=',' read -ra parts <<< "$pattern"
  for p in "${parts[@]}"; do
    p="${p//\/dev\/disk\/by-id/$dir}"
    for m in $p; do [ -e "$m" ] && got="$got $(basename "$m")"; done
  done
  got="$(echo $got | tr ' ' '\n' | sort | tr '\n' ' ' | sed 's/ $//')"
  if [ "$got" = "$want" ]; then echo "ok: $name"; else echo "FAIL: $name: matched [$got], wanted [$want]"; fail=1; fi
  rm -rf "$dir"
}

S=nvme-Amazon_EC2_NVMe_Instance_Storage
E=nvme-Amazon_Elastic_Block_Store_vol0123456789abcdef0
boot=("$E" "$E-ns-1" "$E-ns-1-part1" "$E-ns-1-part128" "$E-part1" "$E-part128" "${E}_1" "${E}_1-part1" "${E}_1-part128" \
  nvme-uuid.7fbe31af-75b4-5032-8f10-d0b7e9c6877a nvme-uuid.7fbe31af-75b4-5032-8f10-d0b7e9c6877a-part1)

check "one disk (real node)" "${S}_AWS239011E3200AF1D34" \
  "${S}_AWS239011E3200AF1D34" "${S}_AWS239011E3200AF1D34-ns-1" "${S}_AWS239011E3200AF1D34_1" \
  nvme-eui.39011e3200af1d3440b4cd0000000001 "${boot[@]}"
check "one disk (second real node)" "${S}_AWS460D1400FA08010D4" \
  "${S}_AWS460D1400FA08010D4" "${S}_AWS460D1400FA08010D4-ns-1" "${S}_AWS460D1400FA08010D4_1" "${boot[@]}"
check "a serial ending in 1" "${S}_AWS460D1400FA0801011" \
  "${S}_AWS460D1400FA0801011" "${S}_AWS460D1400FA0801011-ns-1" "${S}_AWS460D1400FA0801011_1" "${boot[@]}"
check "two disks" "${S}_AWS1111111111111111A ${S}_AWS2222222222222222B" \
  "${S}_AWS1111111111111111A" "${S}_AWS1111111111111111A-ns-1" "${S}_AWS1111111111111111A_1" \
  "${S}_AWS2222222222222222B" "${S}_AWS2222222222222222B-ns-1" "${S}_AWS2222222222222222B_1" "${boot[@]}"
check "no instance-store disk" "" "${boot[@]}"
exit $fail
