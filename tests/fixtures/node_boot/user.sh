#!/bin/bash
set -e -o pipefail
exec 3>&1
(umask 077 && mkdir -p "$HOME/.3lc-node-agent")
touch "$HOME/.3lc-node-agent/bootstrap.log" && chmod 600 "$HOME/.3lc-node-agent/bootstrap.log"
exec >> "$HOME/.3lc-node-agent/bootstrap.log" 2>&1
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
  if [ -z "$boot_log_quoted" ]; then
    tail -n 30 "$HOME/.3lc-node-agent/bootstrap.log" | redact | cut -c1-200 | sed 's/^/3LC_BOOT_LOG /' >&3 || true
  fi
}
trap boot_exit EXIT
report "$stage"
(umask 077 && mkdir -p "$HOME/.3lc-node-agent")
for _tlc_inherited_name in ${!TLC_NODE_@}; do
unset "$_tlc_inherited_name"
done
unset _tlc_inherited_name
unset TLC_API_KEY TLC_BOOTSTRAP_TOKEN TLC_COMPUTE_TOKEN TLC_CONFIG_API_KEY TLC_NODE_AGENT_WHEEL_URLS TLC_NODE_COPY_ENV_NAMES TLC_NODE_CORE_SPEC TLC_NODE_WORKER_ENV_NAMES
stage="installing uv"
report "$stage"
if [ "$("$HOME/.3lc-node-agent/bin/uv" --version 2>/dev/null | cut -d' ' -f2)" != 0.13.10 ]; then
  if ! command -v curl >/dev/null 2>&1; then
    echo "curl is not on this machine, and uv's installer needs it"
    false
  fi
  curl --proto '=https' --tlsv1.2 -LsSf --connect-timeout 15 --max-time 120 --retry 3 --retry-connrefused \
    https://astral.sh/uv/0.13.10/install.sh | env UV_UNMANAGED_INSTALL="$HOME/.3lc-node-agent/bin" sh
fi
if [ ! -x "$HOME/.3lc-node-agent/bin/uv" ]; then
  echo "uv is not at $HOME/.3lc-node-agent/bin/uv after its installer ran"
  false
fi
export PATH="$HOME/.3lc-node-agent/bin:$PATH"
export TLC_COMPUTE_UV="$HOME/.3lc-node-agent/bin/uv"
stage="creating Python environment"
report "$stage"
[ -x "$HOME/.3lc-node-agent/venv/bin/python" ] || uv venv --clear "$HOME/.3lc-node-agent/venv" --python 3.12
stage="installing Compute Service"
report "$stage"
echo 'installing 3lc-compute==1.3.0.dev5'
export UV_INDEX_STAGING_USERNAME=reader
export UV_INDEX_STAGING_PASSWORD='it'"'"'s $ecret'
uv pip install --python "$HOME/.3lc-node-agent/venv/bin/python" --index-strategy unsafe-first-match --index staging=https://staging.example.test/simple --upgrade-package 3lc-compute --upgrade-package 3lc 3lc-compute==1.3.0.dev5 3lc==3.6.0.dev4
stage="checking the GPU"
report "$stage"
if gpus=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null) && [ -n "$gpus" ]; then
  while IFS= read -r gpu; do report "gpu: $gpu"; done <<< "$(printf '%s\n' "$gpus" | head -n 8)"
else
  report "gpu: nvidia-smi sees no GPU"
fi
