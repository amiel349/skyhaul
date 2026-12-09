#!/bin/sh
# Run as the Redis image's redis user. Only password hashes
# enter the private ACL file. Redis reads it afresh on every container start.
set -eu
: "${REDISCLI_AUTH:?}" "${COPILOT_REDIS_PASSWORD:?}"
if [ "$REDISCLI_AUTH" = "$COPILOT_REDIS_PASSWORD" ]; then
    echo "Redis and Copilot require different passwords." >&2
    exit 1
fi
umask 077
acl=${TMPDIR:-/tmp}/skyhaul-users.acl
digest() { printf '%s' "$1" | sha256sum | cut -d ' ' -f 1; }
{
    printf 'user default on #%s ~* &* +@all\n' "$(digest "$REDISCLI_AUTH")"
    printf 'user copilot on #%s ~copilot:* +ping +get +set +del +getdel +incr +expire +ttl +eval +time +zrangebyscore +zremrangebyscore +zadd +rpush +ltrim +lrange +multi +exec\n' "$(digest "$COPILOT_REDIS_PASSWORD")"
} > "$acl"
exec redis-server --aclfile "$acl"
