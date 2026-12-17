#!/usr/bin/env bash
# Sets the booktotree programs up on a Linux computer. Run it once, in a
# terminal, from the folder the .py files are in:
#
#   ./setup_linux.sh
#
# It is safe to run again, and it has to be run again if this folder is moved.
# What it does:
#   1. installs the system packages the counter window needs (asks for your
#      password; Fedora only - elsewhere it names what is missing)
#   2. makes .venv, this folder's own Python environment, with pystray in it
#   3. adds the four programs to the applications menu
#   4. on GNOME, switches on the extension that shows the icon by the clock
set -u
cd "$(dirname "$(readlink -f "$0")")" || exit 1
here=$PWD
tray_extension="appindicatorsupport@rgcjonas.gmail.com"
on_gnome=false
case "${XDG_CURRENT_DESKTOP:-}" in *GNOME*) on_gnome=true ;; esac
todo=()

echo "== 1. System packages"
missing=()
python3 -c 'import tkinter' 2>/dev/null || missing+=(python3-tkinter)
python3 -c 'from PIL import _imagingtk' 2>/dev/null || missing+=(python3-pillow-tk)
python3 -c 'import gi' 2>/dev/null || missing+=(python3-gobject)
command -v secret-tool >/dev/null || missing+=(libsecret)
command -v notify-send >/dev/null || missing+=(libnotify)
extension_dir="/usr/share/gnome-shell/extensions/$tray_extension"
if $on_gnome && [ ! -d "$extension_dir" ] && ! gnome-extensions info "$tray_extension" >/dev/null 2>&1; then
    missing+=(gnome-shell-extension-appindicator)
fi
if [ ${#missing[@]} -eq 0 ]; then
    echo "   all there"
elif command -v dnf >/dev/null && [ -t 0 ]; then
    echo "   installing: ${missing[*]}"
    sudo dnf install "${missing[@]}" || todo+=("Install these, then run this again: sudo dnf install ${missing[*]}")
elif command -v dnf >/dev/null; then
    todo+=("Install these, then run this again: sudo dnf install ${missing[*]}")
else
    todo+=("Install your system's packages for these (the names are Fedora's), then run this again: ${missing[*]}")
fi

echo "== 2. Python environment (.venv)"
# Made from the system's Python so that it sees the system's tkinter, Pillow
# and GTK; only pystray is downloaded.
if [ ! -x .venv/bin/python ] || ! grep -q '^include-system-site-packages = true' .venv/pyvenv.cfg 2>/dev/null; then
    rm -rf .venv
    python3 -m venv --system-site-packages .venv || { echo "   could not make .venv" >&2; exit 1; }
fi
.venv/bin/python -m pip install --quiet --disable-pip-version-check -r requirements.txt \
    || todo+=("pystray could not be downloaded: check the internet connection and run this again")
echo "   $(.venv/bin/python --version) in $here/.venv"

echo "== 3. Applications menu"
apps="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
icons="${XDG_DATA_HOME:-$HOME/.local/share}/icons/hicolor/128x128/apps"
mkdir -p "$apps" "$icons"
cp booktotree_icon.png "$icons/booktotree.png"
entry() {   # file name, program, window class, name, comment
    cat > "$apps/$1.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=$4
Comment=$5
Exec="$here/booktotree.sh" $2
Path=$here
Icon=booktotree
Terminal=false
Categories=Office;
StartupWMClass=$3
EOF
}
entry booktotree         counter Booktotree         "booktotree records counter"    "Books and individuals reviewed, by week and pay period"
entry booktotree-review  review  booktotree-review  "booktotree merge review"       "Merge review in the Review Console, with Claude or Gemini beside it, and auto review"
entry booktotree-tree    tree    booktotree-tree    "booktotree tree review"        "Tree review in the Review Console, with Claude or Gemini beside it"
entry booktotree-extract extract booktotree-extract "booktotree extraction review"  "Extraction review in the Review Console, with Claude or Gemini beside it"
chmod +x booktotree.sh setup_linux.sh
command -v update-desktop-database >/dev/null && update-desktop-database "$apps" 2>/dev/null
echo "   four entries, all named booktotree ..."

echo "== 4. Icon by the clock"
tray_shown() {
    gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
        --method org.freedesktop.DBus.NameHasOwner org.kde.StatusNotifierWatcher 2>/dev/null | grep -q true
}
if tray_shown; then
    echo "   this desktop shows one"
elif ! $on_gnome; then
    echo "   this desktop has no place for one: closing the counter window will stop it"
elif gnome-extensions info "$tray_extension" >/dev/null 2>&1; then
    gnome-extensions enable "$tray_extension" 2>/dev/null
    sleep 2
    tray_shown && echo "   switched on" || todo+=("Log out and back in: GNOME shows the icon by the clock only after that")
elif [ -d "$extension_dir" ]; then
    # Installed a moment ago. GNOME only sees a new extension at the next
    # log-in, so it is put on the list of those to switch on then.
    gsettings set org.gnome.shell enabled-extensions "$(python3 -c '
import ast, sys
items = ast.literal_eval(sys.argv[1].replace("@as ", ""))
print(items if sys.argv[2] in items else items + [sys.argv[2]])' \
        "$(gsettings get org.gnome.shell enabled-extensions)" "$tray_extension")"
    todo+=("Log out and back in: GNOME shows the icon by the clock only after that")
else
    echo "   the extension is not installed yet"
fi

echo "== 5. For the three review windows"
browser=""
for name in microsoft-edge microsoft-edge-stable google-chrome google-chrome-stable chromium chromium-browser brave-browser; do
    command -v "$name" >/dev/null && { browser=$name; break; }
done
[ -n "$browser" ] && echo "   browser: $browser" || todo+=("Install Microsoft Edge, Chrome or Chromium: the review windows open in one of them")
command -v claude >/dev/null && echo "   Claude Code: $(command -v claude)" \
    || todo+=("Install Claude Code and run 'claude' once to sign in: the review windows ask Claude through it")

echo
if [ ${#todo[@]} -eq 0 ]; then
    echo "Done. Start the programs from the applications menu (search for booktotree) or with ./booktotree.sh"
else
    echo "Still to do:"
    for line in "${todo[@]}"; do echo "  - $line"; done
fi
