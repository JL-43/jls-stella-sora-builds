#!/bin/sh
# Opens the Stella Sora build tool in your browser. Ctrl+C in this terminal stops it.
# Uses the saved data only (no requests to StellaBase; `python3 ss.py refresh` fetches new data).
# First (re)builds the Vue UI (web/ -> web/dist/) when its sources changed and npm is available.
cd "$(dirname "$0")" || exit 1

# Node may be installed per user in ~/.local/bin; launchers that don't read shell startup files miss it.
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) PATH="$HOME/.local/bin:$PATH"; export PATH ;; esac

ui_stale() {
  [ ! -f web/dist/index.html ] && return 0
  [ -n "$(find web/src web/index.html web/vite.config.js web/package.json web/package-lock.json \
            -newer web/dist/index.html 2>/dev/null | head -n 1)" ]
}

if ui_stale; then
  if command -v npm >/dev/null 2>&1; then
    echo "Building the UI…"
    (
      cd web || exit 1
      # Install exactly what package-lock.json pins, only when node_modules is missing or out of date.
      if [ ! -f node_modules/.package-lock.json ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then
        npm ci || exit 1
      fi
      npm run build
    ) || { echo "! UI build failed (see above)."; [ -f web/dist/index.html ] || exit 1; echo "  Using the previous build."; }
  elif [ -f web/dist/index.html ]; then
    echo "! The UI sources changed but npm wasn't found; serving the previous build (see README: Working on the UI)."
  else
    echo "! The UI isn't built and npm wasn't found. Install Node (see README), then run ./start.sh again."
  fi
fi

# serve writes the data files into web/dist, then serves it.
exec python3 ss.py serve "$@"
