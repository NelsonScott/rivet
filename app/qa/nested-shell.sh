# Sourced (after private-runtime.sh) by every QA script that starts a nested headless gnome-shell.
#
# qa_mask_services     keep desktop services no QA run uses off the private session bus
# qa_wait_display LOG  wait for the shell's Wayland display name in LOG; prints it, or returns 1
#
# Why the mask: a nested session otherwise activates portals, gvfs, evolution, online accounts and
# the file indexer. Together they hold 10 or so inotify instances per session, and a user has 128
# (fs.inotify.max_user_instances): without a free one the app cannot watch state.json and a
# scenario checks less than it says, still green. The indexer would also start on the real HOME.
qa_mask_services() {
  local dir=$XDG_RUNTIME_DIR/dbus-1/services f name; mkdir -p "$dir"
  for f in /usr/share/dbus-1/services/*; do
    name=$(sed -n 's/^Name=//p' "$f" | head -1)
    case "$name" in org.freedesktop.portal.*|org.freedesktop.impl.portal.*|org.gtk.vfs.*|org.gnome.Nautilus*|org.freedesktop.FileManager1|org.freedesktop.LocalSearch3*|org.freedesktop.Tracker3.*|org.gnome.evolution.dataserver.*|org.gnome.OnlineAccounts|org.gnome.Identity|org.gnome.Shell.CalendarServer)
      printf '[D-BUS Service]\nName=%s\nExec=/bin/false\n' "$name" > "$dir/$name.service" ;;
    esac
  done
  dbus-send --session --print-reply --dest=org.freedesktop.DBus / org.freedesktop.DBus.ReloadConfig > /dev/null
}

qa_wait_display() {
  local wd=""
  for _ in $(seq 1 200); do
    sleep 0.2
    wd=$(grep -o "Using Wayland display name '[^']*'" "$1" 2>/dev/null | head -1 | sed "s/.*'\(.*\)'/\1/")
    [ -n "$wd" ] && { echo "$wd"; return 0; }
  done
  return 1
}
