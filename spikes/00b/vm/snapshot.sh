#!/usr/bin/env bash
# Offline snapshots of the 0B guest (D31). libvirt refuses internal snapshots for pflash (UEFI) guests,
# so the guest is shut off and each disk gets a qcow2 internal snapshot; the UEFI variable store is copied.
#   ./snapshot.sh <vm_dir> create|revert|list|delete <tag>
set -euo pipefail
VM_DIR=$(realpath "$1"); OP=$2; TAG=${3:-}
NAME=${NAME:-clipper-0b}
CONN=qemu:///session
state=$(virsh -c "$CONN" domstate "$NAME")
if [ "$OP" != list ] && [ "$state" != "shut off" ]; then
  echo "guest is '$state'; shut it off first" >&2; exit 1
fi
cd "$VM_DIR"
case "$OP" in
  create) for d in system data; do qemu-img snapshot -c "$TAG" $d.qcow2; done; cp OVMF_VARS.fd "OVMF_VARS.$TAG.fd" ;;
  revert) for d in system data; do qemu-img snapshot -a "$TAG" $d.qcow2; done; cp "OVMF_VARS.$TAG.fd" OVMF_VARS.fd ;;
  delete) for d in system data; do qemu-img snapshot -d "$TAG" $d.qcow2; done; rm -f "OVMF_VARS.$TAG.fd" ;;
  list)   qemu-img snapshot -l system.qcow2 ;;
  *) echo "unknown op $OP" >&2; exit 2 ;;
esac
