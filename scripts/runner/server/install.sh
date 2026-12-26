#!/bin/bash
# Run once as root from this directory. The SSH daemon needs no configuration changes.
set -euo pipefail
[[ $EUID = 0 && $# = 2 && $1 =~ ^[a-z0-9]{24}$ ]] || {
    echo 'Usage: install.sh COOLIFY_POSTGRES_CONTAINER runner_key.pub' >&2
    exit 64
}
container=$1
key=$2
home=/var/lib/rk-actions
lib=/usr/local/lib/rk-actions
rule=/etc/sudoers.d/rk-actions
for cmd in /usr/bin/{docker,nc,sudo,env} /usr/sbin/{visudo,useradd,runuser}; do
    test -x "$cmd"
done
test "$(docker inspect --type container --format '{{.Name}}' "$container")" = "/$container"
[[ $(docker inspect --type container --format '{{.Config.Image}}' "$container") == postgres:18* ]]
ssh-keygen -lf "$key" >/dev/null
pub=$(awk 'NR==1 && $1=="ssh-ed25519" {print $1, $2}' "$key")
[[ $pub =~ ^ssh-ed25519\ [A-Za-z0-9+/=]+$ ]]
if getent passwd rk-actions >/dev/null || getent group rk-actions >/dev/null ||
    [[ -e "$lib" || -e "$rule" || -e "$home" ]]; then
    echo "An account or path already exists. Inspect it before changing the installation." >&2
    exit 1
fi
umask 077
stage=$(mktemp -d)
trap 'rm -f -- "$stage"/{addr,rule,keys}; rmdir "$stage"' EXIT
sed "s/@CONTAINER@/$container/" db-address > "$stage/addr"
printf '%s\n' 'rk-actions ALL=(root) NOPASSWD: /usr/local/lib/rk-actions/db-address ""' > "$stage/rule"
printf 'restrict,command="db-stream" %s\n' "$pub" > "$stage/keys"
visudo -c -f "$stage/rule"
test -n "$(sh "$stage/addr")"
install -d -o root -g root -m 755 "$lib" "$home" "$home/.ssh"
install -o root -g root -m 755 db-stream "$lib/db-stream"
install -o root -g root -m 755 "$stage/addr" "$lib/db-address"
useradd --system --no-create-home --user-group --home-dir "$home" --shell "$lib/db-stream" rk-actions
install -o root -g root -m 440 "$stage/rule" "$rule"
test "$(runuser -u rk-actions -- /usr/bin/sudo -n "$lib/db-address")" = "$(sh "$stage/addr")"
# Activate only after the account and resolver have been checked.
install -o root -g root -m 644 "$stage/keys" "$home/.ssh/authorized_keys"
echo "The restricted database stream is ready."
