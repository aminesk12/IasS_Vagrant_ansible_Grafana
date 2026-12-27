# A container that behaves like a small Ubuntu server: systemd, SSH, sudo. Nothing else
# is installed here, because configuring servers is Ansible's job.
FROM ubuntu:24.04
RUN apt-get update -q \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y -q --no-install-recommends \
       systemd systemd-sysv dbus openssh-server sudo python3 ca-certificates \
    && rm -rf /var/lib/apt/lists/* /etc/ssh/ssh_host_* \
    && useradd --create-home --shell /bin/bash ops \
    && echo 'ops ALL=(ALL) NOPASSWD:ALL' > /etc/sudoers.d/ops \
    && printf '[Unit]\nBefore=ssh.service\n[Service]\nType=oneshot\nExecStart=/usr/bin/install -m 600 /etc/fleet/ssh_host_ed25519_key /etc/fleet/ssh_host_ed25519_key.pub /etc/ssh/\n[Install]\nWantedBy=multi-user.target\n' > /etc/systemd/system/ssh-keys.service \
    && systemctl enable ssh-keys.service \
    && systemctl disable ssh.socket && systemctl enable ssh.service \
    && printf 'HostKey /etc/ssh/ssh_host_ed25519_key\nAuthorizedKeysFile .ssh/authorized_keys /etc/fleet/id_ed25519.pub\n' > /etc/ssh/sshd_config.d/10-fleet.conf
COPY keys.sh /usr/local/bin/fleet-keys
ENV container=docker
STOPSIGNAL SIGRTMIN+3
CMD ["/sbin/init"]
