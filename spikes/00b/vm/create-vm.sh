#!/usr/bin/env bash
# Proof 0B (D31): define the disposable Pop!_OS 24.04 test guest in the user's libvirt session.
#   ./create-vm.sh <vm_dir> <iso>
# Session mode (qemu:///session) runs QEMU as the invoking user: no host sudo, no permission changes.
# Network: QEMU user networking with SSH forwarded to 127.0.0.1:${SSH_PORT}. The link can be cut at run
# time for the offline tests (see net.sh). Firmware: OVMF (UEFI, no Secure Boot). Disks:
#   system.qcow2 40 GiB (vda)  - OS and packages
#   data.qcow2    2 GiB (vdb)  - small filesystem for disk-full tests (check 9.7)
# Snapshots are taken offline with snapshot.sh (libvirt refuses internal snapshots with pflash firmware).
set -euo pipefail
VM_DIR=$(realpath "$1"); ISO=$(realpath "$2")
NAME=${NAME:-clipper-0b}
SSH_PORT=${SSH_PORT:-2230}
CONN=qemu:///session
OVMF_CODE=/usr/share/OVMF/OVMF_CODE_4M.fd
OVMF_VARS=/usr/share/OVMF/OVMF_VARS_4M.fd

cd "$VM_DIR"
[ -e system.qcow2 ] || qemu-img create -q -f qcow2 system.qcow2 40G
[ -e data.qcow2 ] || qemu-img create -q -f qcow2 data.qcow2 2G
[ -e OVMF_VARS.fd ] || cp "$OVMF_VARS" OVMF_VARS.fd

cat > "$NAME.xml" <<EOF
<domain type='kvm' xmlns:qemu='http://libvirt.org/schemas/domain/qemu/1.0'>
  <name>$NAME</name>
  <memory unit='GiB'>8</memory>
  <vcpu>4</vcpu>
  <os>
    <type arch='x86_64' machine='q35'>hvm</type>
    <loader readonly='yes' type='pflash'>$OVMF_CODE</loader>
    <nvram>$VM_DIR/OVMF_VARS.fd</nvram>
    <boot dev='hd'/>
    <boot dev='cdrom'/>
  </os>
  <features><acpi/><apic/></features>
  <cpu mode='host-passthrough'/>
  <clock offset='utc'/>
  <on_poweroff>destroy</on_poweroff>
  <on_reboot>restart</on_reboot>
  <devices>
    <disk type='file' device='disk'>
      <driver name='qemu' type='qcow2' cache='none' io='native' discard='unmap'/>
      <source file='$VM_DIR/system.qcow2'/>
      <target dev='vda' bus='virtio'/>
    </disk>
    <disk type='file' device='disk'>
      <driver name='qemu' type='qcow2' cache='none' io='native'/>
      <source file='$VM_DIR/data.qcow2'/>
      <target dev='vdb' bus='virtio'/>
    </disk>
    <disk type='file' device='cdrom'>
      <driver name='qemu' type='raw'/>
      <source file='$ISO'/>
      <target dev='sda' bus='sata'/>
      <readonly/>
    </disk>
    <controller type='usb' model='qemu-xhci'/>
    <input type='tablet' bus='usb'/>
    <graphics type='spice' autoport='yes'><listen type='none'/></graphics>
    <video><model type='virtio' heads='1' primary='yes'/></video>
    <channel type='spicevmc'><target type='virtio' name='com.redhat.spice.0'/></channel>
    <rng model='virtio'><backend model='random'>/dev/urandom</backend></rng>
  </devices>
  <qemu:commandline>
    <qemu:arg value='-netdev'/>
    <qemu:arg value='user,id=n0,hostfwd=tcp:127.0.0.1:$SSH_PORT-:22'/>
    <qemu:arg value='-device'/>
    <qemu:arg value='virtio-net-pci,netdev=n0,mac=52:54:00:0b:00:01,bus=pcie.0,addr=0x18'/>
  </qemu:commandline>
</domain>
EOF
virsh -c "$CONN" define "$NAME.xml"
echo "defined $NAME; open the console with: virt-manager -c $CONN --show-domain-console $NAME"
