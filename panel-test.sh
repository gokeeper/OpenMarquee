#!/usr/bin/env bash
# Run from an extracted Linux checkout without installing OpenMarquee globally.
set -euo pipefail
cd -- "$(dirname -- "$0")"

env_dir=${VIRTUAL_ENV:-"$HOME/codes/.headless"}
if [[ -x "$env_dir/bin/python" ]]; then
    python_bin="$env_dir/bin/python"
    pip_cmd=("$env_dir/bin/pip")
else
    python_bin=python3
    pip_cmd=(python3 -m pip)
fi
if ! "$python_bin" -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "OpenMarquee needs Python 3.11 or newer and pip." >&2
    exit 1
fi

tag=$("$python_bin" -c 'import sys, sysconfig; print(sys.implementation.cache_tag, sysconfig.get_platform(), sep="-")')
deps="build/panel-deps-$tag"
if [[ ! -f "$deps/.ready" || constraints.txt -nt "$deps/.ready" || pyproject.toml -nt "$deps/.ready" ]]; then
    echo "Installing Bluetooth test dependencies under $deps..."
    mkdir -p "$deps"
    requirements=$("$python_bin" -c '
import tomllib
with open("pyproject.toml", "rb") as manifest:
    project = tomllib.load(manifest)["project"]
print(*project["dependencies"], *project["optional-dependencies"]["ipixel"], sep="\n")
')
    "${pip_cmd[@]}" install --disable-pip-version-check --target "$deps" --upgrade \
        -c constraints.txt -r /dev/stdin <<< "$requirements"
    touch "$deps/.ready"
fi

export PYTHONPATH="$PWD/src:$PWD/$deps"
exec "$python_bin" -S -m openmarquee panel-test "$@"
