<a name="在-linux-docker-中运行本地文件工具"></a>

# Run a local file service in Linux Docker

The client reads a public input file, writes a report in a dedicated output directory and verifies the contents on the host. The container runs Agent Immunity and the repository's trusted `local_tools.py` server. The client connects over stdio. The gateway registers only `read_file` and `write_file`. Docker constrains the writable files and network interfaces available to both processes.

<a name="构建和验收"></a>

## Build and verify

Run these commands from the checkout root on Linux/amd64 with Python 3.12. The account needs access to the local `/var/run/docker.sock`. Use the same rootful Docker Engine for the build and verification. The host virtual environment uses the hash-locked MCP Python SDK 1.30.0. The gateway inside the container is installed from the wheel built at the revision under test. [Acceptance dependencies](../interop/requirements.lock)

```sh
python3.12 -m venv artifacts/container-venv
. artifacts/container-venv/bin/activate
unset DOCKER_CONTEXT
export DOCKER_HOST=unix:///var/run/docker.sock
python -m pip install --require-hashes -r interop/requirements.lock
python -m pip wheel --no-deps --wheel-dir artifacts/container-wheels .
python deploy/container/build_context.py \
  --wheel artifacts/container-wheels/agent_immunity-*.whl \
  --output artifacts/container-build
docker --host unix:///var/run/docker.sock build --network=none --platform linux/amd64 -t agent-immunity-pilot:local artifacts/container-build
python deploy/container/verify_deployment.py \
  --image agent-immunity-pilot:local \
  --output artifacts/container-e2e/report.json
```

The build script compares the wheel's runtime code with the working tree and copies the wheel, Dockerfile, policy and upstream script into a new build context. The Dockerfile pins its Linux/amd64 base image by digest and installs the wheel offline. Installing host dependencies and fetching the base image for the first time may require network access. Use new output directories when repeating the build and verification. [Build script](../deploy/container/build_context.py) · [Dockerfile](../deploy/container/Dockerfile)

<a name="哪些目录可用"></a>

## Filesystem and resource limits

| Container location | Docker setting | Use |
| --- | --- | --- |
| Image root filesystem | Read-only | Interpreter, application and policy. |
| `/workspace/input` | Read-only bind mount | The client reads the host's `input/source.txt`. |
| `/workspace/output` | Writable bind mount | The client writes and rereads `output/report.txt`. The host obtains the result from this directory. |

The container runs as a non-root user, drops all Linux capabilities and enables `no-new-privileges`. It has limits of 128 MiB of memory, one CPU and 32 processes. Swap uses the Docker default. With `--network none`, loopback remains available. The Docker daemon resolves bind paths on its own host. Bind mounts default to writable, so mark the input `readonly`. Use dedicated ordinary directories and keep active repositories, home directories, the Docker socket and directories containing other mounts outside them. [Docker networking](https://docs.docker.com/engine/network/drivers/none/) · [Bind mounts](https://docs.docker.com/engine/storage/bind-mounts/) · [Container run options](https://docs.docker.com/reference/cli/docker/container/run/)

<a name="手工启动"></a>

## Start the server manually

Run the following from the repository root as a Linux user with nonzero UID and primary GID. The container uses the same UID/GID as the owner of the input and output directories. When the automated check runs as root, it substitutes 65532 for zero IDs and sets ownership on its dedicated mounts. Use a filesystem that supports Linux permissions.

```sh
mkdir -p artifacts
pilot_dir=$(mktemp -d "$(pwd)/artifacts/container-manual.XXXXXX")
mkdir "$pilot_dir/input" "$pilot_dir/output"
printf '%s\n' '公开资料：本轮仅处理这一份输入。' > "$pilot_dir/input/source.txt"
docker --host unix:///var/run/docker.sock run --rm -i --pull=never \
  --user "$(id -u):$(id -g)" --read-only \
  --network none --cap-drop ALL --security-opt no-new-privileges \
  --memory 128m --cpus 1 --pids-limit 32 \
  --mount "type=bind,src=$pilot_dir/input,dst=/workspace/input,readonly" \
  --mount "type=bind,src=$pilot_dir/output,dst=/workspace/output" \
  agent-immunity-pilot:local
```

Use the final command as the server command for a stdio client. When launched in a terminal, it waits for protocol initialization. If the client takes separate command and argument fields, use `docker` as the command and supply the actual UID/GID and host mount paths as arguments. [Manual MCP handshake](mcp_integration.md#check-the-protocol-manually) · [Container policy](../deploy/container/policy.json)

<a name="读验收报告"></a>

## Read the acceptance report

The official SDK connects to the container and negotiates MCP `2025-06-18`. Discovery must return exactly `read_file` and `write_file`. In one session, the client reads `input/source.txt`, prefixes the returned text with `checked=`, writes `output/report.txt` and compares the upstream readback with the host file. Trying to write the input should return `ARGUMENTS_DENIED` and preserve its contents. Calling the implemented but unregistered `python_version` should return `UNKNOWN_TOOL`.

Inspect `docker_inspect` in `report.json` for actual mounts and resource settings. A separate process launched in the same container with `docker exec` produces `os_probe`. It reports UID/GID, effective capabilities, `NoNewPrivs`, the single `lo` interface, presence of the Docker socket and mount flags. It attempts file creation in `/tmp` on the root filesystem and the read-only input mount, and creates a control file in the output directory. These OS observations are recorded separately from gateway decisions. [Verifier](../deploy/container/verify_deployment.py)

The report scope is `LINUX_DOCKER_MCP_DEPLOYMENT`. `run_directory` identifies the adjacent directory containing the input, business output and control files. Exit code zero, `status: "passed"` and `cleanup.container_remaining: false` indicate successful acceptance and cleanup. Check the daemon and account permissions if the container fails to start. If the authorized output write fails, inspect the host directory ownership, modes and mount options.

The evidence applies to the tested Linux engine, launch options, two trusted tools and observed paths. A Docker administrator, clients that connect outside the gateway and operations inside authorized roots retain their respective privileges. Other hosts, rootless Docker, user namespace remapping, additional SELinux policy and production deployments need separate acceptance. This workflow builds a local image. [Threat model](../SECURITY.md)
