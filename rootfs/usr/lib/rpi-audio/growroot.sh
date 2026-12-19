#!/bin/sh
# Grow the root partition (always the last one) and its ext4 filesystem to the end of the disk.
set -eu
src=$(findmnt -no SOURCE /)
name=${src#/dev/}
disk=/dev/$(lsblk -no PKNAME "$src")
part=$(cat "/sys/class/block/$name/partition")
echo ", +" | sfdisk --no-reread --no-tell-kernel --force -N "$part" "$disk"
partx -u "$disk"
resize2fs "$src"
rm -f /etc/rpi-growroot-pending
