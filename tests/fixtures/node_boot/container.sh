#!/bin/bash
set -e -o pipefail
exec 3>&1
stage=initializing
boot_log_quoted=
trap 'exit 143' TERM
report() { printf '3LC_BOOT %s\n' "$1" >&3; }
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
}
trap boot_exit EXIT
{ _tlc_xtrace=$-; set +x; } 2>/dev/null
declare +x _tlc_node_tls_cert="$TLC_NODE_TLS_CERT"
declare +x _tlc_node_tls_key="$TLC_NODE_TLS_KEY"
declare +x _tlc_node_tls_mode="$TLC_NODE_TLS_MODE"
unset TLC_NODE_TLS_CERT TLC_NODE_TLS_KEY TLC_NODE_TLS_MODE
case $_tlc_xtrace in *x*) set -x ;; esac
report "$stage"
(umask 077 && mkdir -p "/opt/3lc-node")
for _tlc_inherited_name in ${!TLC_NODE_@}; do
case $_tlc_inherited_name in TLC_NODE_PIP_INDEX_URLS|TLC_NODE_PIP_INDEX_STAGING_URL|TLC_NODE_PIP_INDEX_STAGING_USERNAME|TLC_NODE_PIP_INDEX_STAGING_PASSWORD|TLC_NODE_TOKEN|TLC_NODE_IDLE_TTL_S|TLC_NODE_WORKER_ENV_NAMES|TLC_NODE_COPY_ENV_NAMES) continue ;; esac
unset "$_tlc_inherited_name"
done
unset _tlc_inherited_name
unset TLC_API_KEY TLC_BOOTSTRAP_TOKEN TLC_COMPUTE_TOKEN TLC_CONFIG_API_KEY TLC_NODE_AGENT_WHEEL_URLS TLC_NODE_COPY_ENV_NAMES TLC_NODE_CORE_SPEC TLC_NODE_WORKER_ENV_NAMES
export TLC_NODE_WORKER_ENV_NAMES='[]'
export TLC_NODE_COPY_ENV_NAMES='[]'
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
"/opt/3lc-agent/bin/python" -c 'import tlc_compute.node_agent'
{ _tlc_xtrace=$-; set +x; } 2>/dev/null
TLC_NODE_TLS_CERT="$_tlc_node_tls_cert" TLC_NODE_TLS_KEY="$_tlc_node_tls_key" TLC_NODE_TLS_MODE="$_tlc_node_tls_mode" exec "/opt/3lc-agent/bin/python" -m tlc_compute.node_agent --host 0.0.0.0 --port 8800 3>&-
