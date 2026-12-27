#!/bin/sh
# Give Ansible a key, and every server an identity that Ansible knows in advance.
# A server only receives its own folder. The private key stays with Ansible.
set -eu
[ -f /control/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -C ansible -f /control/id_ed25519
: > /control/known_hosts
for server in lb:10.77.0.11 web1:10.77.0.21 web2:10.77.0.22 db:10.77.0.31 ops:10.77.0.41; do
  dir=/servers/${server%%:*}
  mkdir -p "$dir"
  [ -f "$dir/ssh_host_ed25519_key" ] || ssh-keygen -q -t ed25519 -N '' -C "${server%%:*}" -f "$dir/ssh_host_ed25519_key"
  cp /control/id_ed25519.pub "$dir/"
  echo "${server##*:} $(cut -d' ' -f1,2 "$dir/ssh_host_ed25519_key.pub")" >> /control/known_hosts
done
