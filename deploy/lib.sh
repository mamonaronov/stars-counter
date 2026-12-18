# Shared helpers for deploy.sh. Caller must set ROOT to the repository root.

load_git_version() {
  if command -v git >/dev/null 2>&1 && git -C "$ROOT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    GIT_COMMIT="$(git -C "$ROOT" rev-parse --short HEAD)"
    GIT_COMMIT_TITLE="$(git -C "$ROOT" log -1 --first-parent --no-merges --pretty=%s)"
    if [[ -z "$GIT_COMMIT_TITLE" ]]; then
      GIT_COMMIT_TITLE="$(git -C "$ROOT" log -1 --pretty=%s)"
    fi
  else
    GIT_COMMIT="unknown"
    GIT_COMMIT_TITLE="unknown"
  fi
  export GIT_COMMIT GIT_COMMIT_TITLE
}

env_file_value() {
  local key="$1" file="$2"
  local val=""
  if [[ -f "$file" ]]; then
    val="$(awk -v k="$key" '
      index($0, k "=") == 1 {
        print substr($0, length(k) + 2)
        exit
      }
    ' "$file")"
  fi
  val="${val%$'\r'}"
  val="${val#"${val%%[![:space:]]*}"}"
  val="${val%"${val##*[![:space:]]}"}"
  printf '%s' "$val"
}

resolve_proxy_mode() {
  local file="$1"
  local raw=""
  local proxy_url=""
  if [[ -f "$file" ]]; then
    raw="$(env_file_value PROXY_MODE "$file")"
    proxy_url="$(env_file_value TELEGRAM_PROXY_URL "$file")"
  fi
  raw="$(printf '%s' "$raw" | tr '[:upper:]' '[:lower:]')"
  if [[ -n "$raw" ]]; then
    case "$raw" in
      direct|mihomo) printf '%s' "$raw" ;;
      *)
        echo "error: PROXY_MODE must be 'direct' or 'mihomo', got '$raw'" >&2
        return 1
        ;;
    esac
  elif [[ -n "$proxy_url" ]]; then
    printf '%s' "mihomo"
  else
    printf '%s' "direct"
  fi
}

run_sudo() {
  if [[ "$(id -u)" -eq 0 ]]; then
    "$@"
  else
    sudo "$@"
  fi
}
