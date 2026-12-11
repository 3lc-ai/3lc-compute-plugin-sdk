#!/bin/bash
set -e -o pipefail
export HOME="/root"
(umask 077 && mkdir -p "/var/log")
touch "/var/log/3lc-node-agent-boot.log" && chmod 600 "/var/log/3lc-node-agent-boot.log"
exec >> "/var/log/3lc-node-agent-boot.log" 2>&1
stage=initializing
boot_log_quoted=
trap 'exit 143' TERM
report() { printf '3LC_BOOT %s\n' "$1" > /dev/console; }
redact() {
  sed -E -e 's/tlc_svc_[A-Za-z0-9_-]+/tlc_svc_REDACTED/g' \
    -e 's/(tlc_[A-Za-z0-9]+_)[A-Za-z0-9_-]{12,}/\1REDACTED/g' \
    -e 's/(:\/\/[^\/[:space:]:@]*:)[^\/[:space:]@]+@/\1REDACTED@/g' \
    -e 's/([Bb][Ee][Aa][Rr][Ee][Rr] +)[A-Za-z0-9._~+\/=-]+/\1REDACTED/g' \
    -e 's/(["'"'"'][A-Za-z0-9_.-]*([Kk][Ee][Yy]|[Tt][Oo][Kk][Ee][Nn]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Cc][Rr][Ee][Dd][Ee][Nn][Tt][Ii][Aa][Ll])[A-Za-z0-9_.-]*["'"'"'] *: *["'"'"'])[^"'"'"']*/\1REDACTED/g' \
    -e 's/([A-Za-z0-9_]*([Kk][Ee][Yy]|[Tt][Oo][Kk][Ee][Nn]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Cc][Rr][Ee][Dd][Ee][Nn][Tt][Ii][Aa][Ll])[A-Za-z0-9_]*=)[^[:space:]]*/\1REDACTED/g' \
    -e 's/([A-Za-z0-9_-]*([Kk][Ee][Yy]|[Tt][Oo][Kk][Ee][Nn]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Cc][Rr][Ee][Dd][Ee][Nn][Tt][Ii][Aa][Ll])[A-Za-z0-9_-]*: +)[^[:space:]]+/\1REDACTED/g' \
    -e 's/(--[A-Za-z0-9_-]*([Kk][Ee][Yy]|[Tt][Oo][Kk][Ee][Nn]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Cc][Rr][Ee][Dd][Ee][Nn][Tt][Ii][Aa][Ll])[A-Za-z0-9_-]* +)[^[:space:]-][^[:space:]]*/\1REDACTED/g' \
    -e 's/(([Kk][Ee][Yy]|[Tt][Oo][Kk][Ee][Nn]|[Ss][Ee][Cc][Rr][Ee][Tt]|[Pp][Aa][Ss][Ss][Ww][Oo][Rr][Dd]|[Cc][Rr][Ee][Dd][Ee][Nn][Tt][Ii][Aa][Ll])[^[:space:]]*( +[A-Za-z]+){0,2}[ :=]+["'"'"']?)[A-Za-z0-9+\/=_-]{24,}/\1REDACTED/g'
}
boot_exit() {
  local code=$?
  if [ "$code" = 0 ]; then return 0; fi
  report "failed: $stage (exit $code)"
  if [ -z "$boot_log_quoted" ]; then
    tail -n 30 "/var/log/3lc-node-agent-boot.log" | redact | cut -c1-200 | sed 's/^/3LC_BOOT_LOG /' > /dev/console || true
  fi
  setsid nohup /bin/bash -c 'sleep 300; for attempt in 1 2 3; do /bin/bash "/opt/3lc-node/terminate-self.sh" && break; sleep 10; done' > /dev/null 2>&1 < /dev/null 3>&- &
}
trap boot_exit EXIT
report "$stage"
(umask 077 && mkdir -p "/opt/3lc-node")
for _tlc_inherited_name in ${!TLC_NODE_@}; do
unset "$_tlc_inherited_name"
done
unset _tlc_inherited_name
unset TLC_API_KEY TLC_BOOTSTRAP_TOKEN TLC_COMPUTE_TOKEN TLC_CONFIG_API_KEY TLC_NODE_AGENT_WHEEL_URLS TLC_NODE_COPY_ENV_NAMES TLC_NODE_CORE_SPEC TLC_NODE_TERMINATE_CMD TLC_NODE_WORKER_ENV_NAMES
export TLC_NODE_COPY_ENV_NAMES='[]'
export TLC_NODE_IDLE_TTL_S=1800
export TLC_NODE_PIP_INDEX_STAGING_PASSWORD='it'"'"'s $ecret'
export TLC_NODE_PIP_INDEX_STAGING_URL=https://staging.example.test/simple
export TLC_NODE_PIP_INDEX_STAGING_USERNAME=reader
export TLC_NODE_PIP_INDEX_URLS=https://staging.example.test/simple
export TLC_NODE_TOKEN=tlc_node_tttttttttttttttttttttttttttttttt
export TLC_NODE_WORKER_ENV_NAMES='[]'
export TLC_RUNTIME_CONFIG=prod
mkdir -p "/opt/3lc-node"
install -m 700 /dev/null "/opt/3lc-node/terminate-self.sh"
cat > "/opt/3lc-node/terminate-self.sh" <<'__3LC_FILE__'
#!/bin/bash
# Ends this machine: the provider's removal, then a power-off whatever came of it.
if [ -z "${TLC_NODE_ENDING:-}" ]; then
  out=/dev/console; { : > "$out"; } 2>/dev/null || out=/dev/null
  TLC_NODE_ENDING=1 setsid nohup /bin/bash "$0" > "$out" 2>&1 < /dev/null &
  exit 0
fi
echo "3LC_NODE powering this machine off"
shutdown -P now || poweroff -f
__3LC_FILE__
export TLC_NODE_TERMINATE_CMD="/bin/bash /opt/3lc-node/terminate-self.sh"
out=/dev/console; { : > "$out"; } 2>/dev/null || out=/dev/null
setsid nohup /bin/bash -c 'sleep 1800; for look in 1 2 3 4 5 6; do (exec 9<>/dev/tcp/127.0.0.1/8800) 2>/dev/null && exit 0; sleep 10; done; echo "3LC_NODE no node agent after 1800 s"; for attempt in 1 2 3; do /bin/bash "/opt/3lc-node/terminate-self.sh" && break; sleep 10; done' > "$out" 2>&1 < /dev/null 3>&- &
stage="installing uv"
report "$stage"
if [ "$("/opt/3lc-node/bin/uv" --version 2>/dev/null | cut -d' ' -f2)" != 0.13.10 ]; then
  if ! command -v curl >/dev/null 2>&1; then
    echo "curl is not on this machine, and uv's installer needs it"
    false
  fi
  curl --proto '=https' --tlsv1.2 -LsSf --connect-timeout 15 --max-time 120 --retry 3 --retry-connrefused \
    https://astral.sh/uv/0.13.10/install.sh | env UV_UNMANAGED_INSTALL="/opt/3lc-node/bin" sh
fi
if [ ! -x "/opt/3lc-node/bin/uv" ]; then
  echo "uv is not at /opt/3lc-node/bin/uv after its installer ran"
  false
fi
export PATH="/opt/3lc-node/bin:$PATH"
export TLC_COMPUTE_UV="/opt/3lc-node/bin/uv"
stage="installing system packages"
report "$stage"
export DEBIAN_FRONTEND=noninteractive
APT="apt-get -o Acquire::http::Timeout=10 -o Acquire::https::Timeout=10 -o Acquire::Retries=1 -o Acquire::Languages=none -o DPkg::Lock::Timeout=120"
missing=""
for package in build-essential python3-dev libgl1 'libglib2.0-0|libglib2.0-0t64'; do
  present=0
  for name in ${package//|/ }; do
    dpkg-query -W -f='${Status}' "$name" 2>/dev/null | grep -q 'ok installed' && present=1
  done
  [ "$present" = 1 ] || missing="$missing ${package%%|*}"
done
if [ -n "$missing" ]; then
  echo "apt: installing$missing"
  if ! timeout 60 $APT update -y; then
    echo "apt: update did not finish in 60s; trying once more"
    timeout 60 $APT update -y || true
  fi
  timeout 300 $APT install -y $missing || echo "apt: install did not complete"
fi
stage="creating Python environment"
report "$stage"
uv venv --clear "/opt/3lc-agent" --python 3.12
stage="installing Compute Service"
report "$stage"
echo 'installing 3lc-compute==1.3.0.dev5'
export UV_INDEX_STAGING_USERNAME="$TLC_NODE_PIP_INDEX_STAGING_USERNAME"
export UV_INDEX_STAGING_PASSWORD="$TLC_NODE_PIP_INDEX_STAGING_PASSWORD"
uv pip install --python "/opt/3lc-agent/bin/python" --index-strategy unsafe-first-match --index staging=https://staging.example.test/simple 3lc-compute==1.3.0.dev5 3lc==3.6.0.dev4
stage="checking the GPU"
report "$stage"
if gpus=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null) && [ -n "$gpus" ]; then
  while IFS= read -r gpu; do report "gpu: $gpu"; done <<< "$(printf '%s\n' "$gpus" | head -n 8)"
else
  report "gpu: nvidia-smi sees no GPU"
fi
stage="starting node agent"
report "$stage"
{ _tlc_xtrace=$-; set +x; } 2>/dev/null
TLC_NODE_TLS_CERT=MIIBcertCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC TLC_NODE_TLS_KEY=MIGHkeyKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKKK TLC_NODE_TLS_MODE=agent nohup "/opt/3lc-agent/bin/python" -m tlc_compute.node_agent --host 0.0.0.0 --port 8800 >> "/var/log/3lc-node-agent.log" 2>&1 < /dev/null 3>&- &
case $_tlc_xtrace in *x*) set -x ;; esac
agent_pid=$!
# An agent that exits at once (a wrong build, a missing module) is otherwise invisible until the host's boot timeout.
for _ in $(seq 1 30); do
  sleep 2
  if ! kill -0 "$agent_pid" 2>/dev/null; then
    agent_status=0
    wait "$agent_pid" || agent_status=$?
    tail -n 40 "/var/log/3lc-node-agent.log" | redact | cut -c1-200 | sed 's/^/3LC_BOOT_LOG /' > /dev/console || true
    boot_log_quoted=1
    exit $((agent_status == 0 ? 1 : agent_status))
  fi
  if (exec 9<>/dev/tcp/127.0.0.1/8800) 2>/dev/null; then
    report "node agent started"
    break
  fi
done
