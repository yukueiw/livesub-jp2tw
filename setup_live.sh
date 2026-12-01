#!/bin/bash
# One-time setup for livesub (live 繁中 subtitles) on an Apple Silicon Mac.
# Safe to run again: anything already installed is skipped.
# Run from this folder:  bash setup_live.sh
set -e
unset PYTHONPATH PYTHONHOME CONDA_PREFIX CONDA_DEFAULT_ENV
export PATH="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:$PATH"
HERE="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/.livesub"

for f in livesub.py audiotap.swift overlay.swift guide.html; do
  [ -f "$HERE/$f" ] || { echo "Missing $f — keep all 5 files in the same folder."; exit 1; }
done

echo "▸ Checking Apple developer tools (needed to build the audio + subtitle helpers)..."
if ! xcode-select -p >/dev/null 2>&1; then
  xcode-select --install || true
  echo "A popup is installing Apple's tools. When it finishes, run this script again."
  exit 1
fi

echo "▸ Checking Homebrew..."
if ! command -v brew >/dev/null; then
  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
  eval "$(/opt/homebrew/bin/brew shellenv)"
fi

echo "▸ Checking uv and Ollama..."
command -v uv >/dev/null || brew install uv
if [ ! -d /Applications/Ollama.app ]; then
  brew install --cask ollama-app || brew install --cask ollama
fi

echo "▸ Building the helpers..."
mkdir -p "${APP}"
cp "$HERE/livesub.py" "$HERE/audiotap.swift" "$HERE/overlay.swift" "$HERE/guide.html" "${APP}/"
swiftc -O "${APP}/audiotap.swift" -o "${APP}/audiotap"
swiftc -O "${APP}/overlay.swift" -o "${APP}/overlay"

echo "▸ Setting up Python (separate from Anaconda/Homebrew)..."
export UV_PYTHON_PREFERENCE=only-managed
uv python install 3.12
[ -x "${APP}/venv/bin/python" ] || uv venv -q --python 3.12 "${APP}/venv"
uv pip install -q --python "${APP}/venv/bin/python" mlx-whisper numpy opencc-python-reimplemented

echo "▸ Adding the 'livesub' command..."
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/livesub" <<EOF
#!/bin/bash
exec "${APP}/venv/bin/python" "${APP}/livesub.py" "\$@"
EOF
chmod +x "$HOME/.local/bin/livesub"
grep -q '.local/bin' "$HOME/.zshrc" 2>/dev/null || echo 'export PATH="$HOME/.local/bin:$PATH"' >> "$HOME/.zshrc"

echo "▸ Downloading the speech model (~1.6 GB, skipped if you have it)..."
"${APP}/venv/bin/python" -c "from huggingface_hub import snapshot_download; snapshot_download('mlx-community/whisper-large-v3-turbo')"

echo "▸ Checking the translation model (~5 GB, skipped if you have it)..."
open -g -j -a Ollama || true
for i in {1..30}; do curl -s localhost:11434/api/tags >/dev/null && break; sleep 1; done
ollama pull qwen3:8b

echo "▸ Creating the Livesub app (double-click to start)..."
BUNDLE="$HOME/Applications/Livesub.app"
rm -rf "$BUNDLE"
mkdir -p "$BUNDLE/Contents/MacOS" "$BUNDLE/Contents/Resources"
cat > "$BUNDLE/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Livesub</string>
  <key>CFBundleDisplayName</key><string>Livesub</string>
  <key>CFBundleIdentifier</key><string>local.livesub.app</string>
  <key>CFBundleExecutable</key><string>Livesub</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
# The app's main program is a tiny compiled launcher that stays running as "Livesub"
# and starts livesub underneath it, so macOS gives the audio permission to Livesub.
cat > "${APP}/launcher.swift" <<'LAUNCH'
import Foundation
let app = FileManager.default.homeDirectoryForCurrentUser.path + "/.livesub"
let logPath = app + "/livesub.log"
if !FileManager.default.fileExists(atPath: logPath) {
    FileManager.default.createFile(atPath: logPath, contents: nil)
}
let log = FileHandle(forWritingAtPath: logPath)
log?.seekToEndOfFile()

let p = Process()
p.executableURL = URL(fileURLWithPath: app + "/venv/bin/python")
p.arguments = [app + "/livesub.py"]
p.currentDirectoryURL = URL(fileURLWithPath: app)
var env = ProcessInfo.processInfo.environment
env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"
p.environment = env
p.standardInput = FileHandle.nullDevice
if let log { p.standardOutput = log; p.standardError = log }
do { try p.run() } catch { exit(1) }
p.waitUntilExit()
exit(p.terminationStatus)
LAUNCH
swiftc -O "${APP}/launcher.swift" -o "$BUNDLE/Contents/MacOS/Livesub"
chmod +x "$BUNDLE/Contents/MacOS/Livesub"

# App icon: white captions bubble on an orange rounded square (skipped quietly if it fails)
cat > /tmp/livesub_icon.swift <<'ICON'
import AppKit
let s: CGFloat = 1024
let img = NSImage(size: NSSize(width: s, height: s))
img.lockFocus()
NSColor(red: 0.76, green: 0.25, blue: 0.05, alpha: 1).setFill()
NSBezierPath(roundedRect: NSRect(x: 100, y: 100, width: 824, height: 824), xRadius: 185, yRadius: 185).fill()
let cfg = NSImage.SymbolConfiguration(pointSize: 460, weight: .semibold)
if let sym = NSImage(systemSymbolName: "captions.bubble.fill", accessibilityDescription: nil)?
    .withSymbolConfiguration(cfg) {
    let tinted = NSImage(size: sym.size)
    tinted.lockFocus()
    sym.draw(at: .zero, from: .zero, operation: .sourceOver, fraction: 1)
    NSColor.white.set()
    NSRect(origin: .zero, size: sym.size).fill(using: .sourceAtop)
    tinted.unlockFocus()
    tinted.draw(in: NSRect(x: (s - sym.size.width) / 2, y: (s - sym.size.height) / 2,
                           width: sym.size.width, height: sym.size.height))
}
img.unlockFocus()
let rep = NSBitmapImageRep(data: img.tiffRepresentation!)!
try! rep.representation(using: .png, properties: [:])!.write(to: URL(fileURLWithPath: CommandLine.arguments[1]))
ICON
ICONSET=/tmp/AppIcon.iconset
rm -rf "$ICONSET" && mkdir -p "$ICONSET"
if swift /tmp/livesub_icon.swift /tmp/livesub_icon.png 2>/dev/null; then
  for sz in 16 32 128 256 512; do
    sips -z $sz $sz /tmp/livesub_icon.png --out "$ICONSET/icon_${sz}x${sz}.png" >/dev/null
    sips -z $((sz*2)) $((sz*2)) /tmp/livesub_icon.png --out "$ICONSET/icon_${sz}x${sz}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$BUNDLE/Contents/Resources/AppIcon.icns" || true
fi
codesign --force --deep -s - "$BUNDLE" >/dev/null 2>&1 || true
touch "$BUNDLE"
# Clear any old permission entry so macOS asks fresh for the rebuilt app.
tccutil reset ScreenCapture local.livesub.app >/dev/null 2>&1 || true

echo
echo "✅ Done."
echo "   • Double-click Livesub in your Applications folder (or Spotlight: Cmd+Space → Livesub)."
echo "   • macOS will ask to allow Livesub to record screen & audio — click Allow,"
echo "     then quit Livesub (menu bar icon → 結束 livesub) and open it again."
echo "   • You can still use the Terminal command:  livesub"
open -R "$BUNDLE"
