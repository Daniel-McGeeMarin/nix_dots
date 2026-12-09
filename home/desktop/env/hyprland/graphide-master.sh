# Open the native Graphide master instance. gdev builds on a worker and
# preserves the instance state and terminal keepers when updating.
set -eu
export PATH="$HOME/.local/bin:$PATH"
exec gdev run master "$@"
