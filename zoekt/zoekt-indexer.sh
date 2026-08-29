#!/bin/sh
set -eu

INDEX_DIR="${ZOEKT_INDEX_DIR:-/data/index}"
REPO_ROOTS="${ZOEKT_REPO_ROOTS:-/data/github-clones:/workspace:/data/agent-mirrors}"
SLEEP_SECONDS="${ZOEKT_INDEX_INTERVAL_SEC:-600}"
META_DIR="${ZOEKT_META_DIR:-/tmp/zoekt-meta}"

mkdir -p "${INDEX_DIR}" "${META_DIR}"

# Prism GitHub clones live at /data/github-clones/<user_id>/<project_id>.
# Search filters expect Zoekt repo names of the form prism-<project_id>.
# zoekt-git-index derives Name from git remotes (no -name flag), so we use
# zoekt-index with a .meta JSON RepositoryDescription instead.
zoekt_repo_name() {
  repo_path="$1"
  base="$(basename "${repo_path}")"
  # UUID project directories under github-clones
  case "${base}" in
    *[!0-9a-fA-F-]* ) ;;
    * )
      # rough UUID length check
      if [ "${#base}" -eq 36 ]; then
        echo "prism-${base}"
        return 0
      fi
      ;;
  esac
  # Explicit override file written by Prism
  if [ -f "${repo_path}/.prism/zoekt-name" ]; then
    tr -d '\r\n' < "${repo_path}/.prism/zoekt-name"
    return 0
  fi
  echo "${base}"
}

old_ifs="${IFS}"
IFS=":"
set -- ${REPO_ROOTS}
IFS="${old_ifs}"

while true; do
  for root in "$@"; do
    if [ ! -d "${root}" ]; then
      continue
    fi
    find "${root}" -type d -name ".git" -print | while IFS= read -r git_dir; do
      repo_path="${git_dir%/.git}"
      name="$(zoekt_repo_name "${repo_path}")"
      meta_file="${META_DIR}/${name}.meta"
      # Minimal RepositoryDescription JSON; Name drives repo: filters and shard prefix.
      printf '%s\n' "{\"Name\":\"${name}\"}" > "${meta_file}"
      echo "Indexing ${repo_path} as ${name}"
      zoekt-index -index "${INDEX_DIR}" -meta "${meta_file}" "${repo_path}" || true
    done
  done
  sleep "${SLEEP_SECONDS}"
done
