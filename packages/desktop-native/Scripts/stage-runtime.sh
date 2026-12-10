#!/bin/bash
# Stage the Aethyros task runtime for the app bundle: a portable CPython (python-build-standalone, as managed by uv),
# the task service's locked dependencies and pgserver (an embedded PostgreSQL), with no build or GUI extras.
#   Scripts/stage-runtime.sh <destination-dir>
# The destination becomes Contents/Resources/python. Everything inside is relocatable; nothing refers back to
# this machine's uv cache, the repository or a virtual environment.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
aethyros="$here/../aethyros"
destination=${1:?Supply the runtime destination directory}
python_version=${AETHYROS_PYTHON_VERSION:-3.12}
pgserver_version=${AETHYROS_PGSERVER_VERSION:-0.1.4}

source_python=$(uv python find --managed-python "$python_version")
source_root=$(cd "$(dirname "$source_python")/.." && pwd -P)
[[ -x "$source_root/bin/python$python_version" ]] || { echo "No managed CPython $python_version found" >&2; exit 1; }

rm -rf "$destination"
mkdir -p "$destination"
# Copy the interpreter without Tk/Tcl, IDLE, the test suite, ensurepip and headers: none are used at run time.
rsync -a --exclude 'lib/python*/test/' --exclude 'lib/python*/idlelib/' --exclude 'lib/python*/tkinter/' \
  --exclude 'lib/python*/turtledemo/' --exclude 'lib/python*/ensurepip/' --exclude 'lib/python*/lib2to3/' \
  --exclude 'lib/python*/__pycache__/' --exclude 'lib/tcl*' --exclude 'lib/tk*' --exclude 'lib/itcl*' --exclude 'lib/thread*' \
  --exclude 'lib/libtcl*' --exclude 'lib/libtk*' --exclude 'lib/python*/lib-dynload/_tkinter*' --exclude 'include/' \
  --exclude 'share/' --exclude 'lib/pkgconfig/' "$source_root/" "$destination/"
rm -f "$destination"/lib/python*/EXTERNALLY-MANAGED

requirements=$(mktemp)
trap 'rm -f "$requirements"' EXIT
(cd "$aethyros" && uv export --no-dev --no-hashes --frozen --no-emit-project) > "$requirements"
echo "pgserver==$pgserver_version" >> "$requirements"
uv pip install --python "$destination/bin/python$python_version" --system --break-system-packages \
  --no-cache --compile-bytecode -r "$requirements"

# Drop what pip and the wheels carry for development only.
find "$destination" -name '__pycache__' -path '*/tests/*' -prune -exec rm -rf {} + 2>/dev/null || true
rm -rf "$destination"/lib/python*/site-packages/pip* "$destination"/bin/pip* "$destination"/bin/idle* "$destination"/bin/2to3*

# The runtime must import everything the service and launcher need, from its own location only.
env -i HOME="$HOME" "$destination/bin/python$python_version" -I -c \
  'import fastapi, uvicorn, httpx, psycopg, pgserver, sys; print("runtime ok", sys.version.split()[0], sys.prefix)'
du -sh "$destination"
