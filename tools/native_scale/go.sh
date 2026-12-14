set -euo pipefail
export HOME=/test/home DISPLAY=:77 XDG_RUNTIME_DIR=/test/xdg LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2 LANG=C.UTF-8
Xvfb :77 -screen 0 1280x720x24 -nolisten tcp -noreset >/test/x.log 2>&1 &
xp=$!
trap 'kill "$xp" "${kp:-}" 2>/dev/null || true' EXIT
for i in $(seq 1 40); do xdpyinfo >/dev/null 2>&1 && break; sleep .15; done
dbus-run-session -- kodi --debug --standalone >/test/console.log 2>&1 &
kp=$!
python3 -u /test/verify.py
