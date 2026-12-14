# V11 T03.2 - Docker Engine opt-in configuration

> **11.0.0-alpha.1:** container management is now enabled in the default
> `docker-compose.yml` (socket mounted, `QNAP_DOCKER_ENABLED` and
> `QNAP_DOCKER_MUTATIONS_ENABLED` set to `true`; actions limited to operators
> and administrators), and the separate `docker-compose.docker-engine.yml`
> override has been removed. The security notes below still apply: anyone who
> controls the panel as an operator can control Docker, which is equivalent to
> root on the NAS. To run without container management, remove the socket
> mount and set `QNAP_DOCKER_ENABLED` to `false`.

## Default behavior

Docker Engine access is disabled by default when the application is configured from environment variables. Existing QNAP monitoring starts normally and no Docker socket is inspected or contacted.

Enable explicitly with `QNAP_DOCKER_ENABLED=true` and provide the local Unix socket at `QNAP_DOCKER_SOCKET_PATH` (default `/var/run/docker.sock`). Unknown boolean values fail closed.

## Optional Compose override

The base `docker-compose.yml` is intentionally unchanged. To opt in, use both files:

```sh
docker compose -f docker-compose.yml -f docker-compose.docker-engine.yml config
docker compose -f docker-compose.yml -f docker-compose.docker-engine.yml up -d
```

On QNAP Container Station, configure the same two Compose files as one project if the UI supports Compose overrides. Otherwise copy the environment and bind mount from the override into the project YAML after reviewing this note.

Before enabling, verify the host socket exists and is a Unix socket:

```sh
test -S /var/run/docker.sock && echo 'DOCKER SOCKET: OK' || echo 'DOCKER SOCKET: MISSING'
```

## Security warning

Access to Docker Engine's socket is effectively equivalent to root-level control of the Docker host. The current V11 client only implements GET requests and the application exposes read-only Docker API routes, but a process compromise in a container that can access the socket may still use the socket to issue other Docker API requests.

The Compose override marks the bind mount `read_only: true` to prevent filesystem-level changes to the mount. **This does not make the Docker API read-only and does not block mutating HTTP methods.** Do not treat it as a security boundary.

Only enable this on a trusted NAS, restrict dashboard access to trusted administrators, keep authentication credentials secure, and do not expose the Docker socket over TCP or the public Internet. Before V11 adds container mutation APIs, introduce an API-method/path allowlisting socket proxy or an equivalent authorization boundary; do not simply add mutating methods to this direct-socket client.

## Compatibility

- Default Compose file remains unchanged and does not mount Docker Socket.
- QNAP monitoring exporters, host mounts, SQLite databases and existing app data are unchanged.
- If the socket is missing or inaccessible, the dashboard reports a disconnected state; NAS monitoring startup is not blocked.
