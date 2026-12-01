// overlay — floating subtitle bar + menu bar icon for livesub.
// Reads JSON lines from stdin: {"zh": "...", "ja": "..."}
// Usage: overlay [--size 30] [--no-ja] [--genre drama] [--guide /path/to/guide.html]
// Writes setting changes to stdout: {"cmd": "genre", "value": "adult"}

import AppKit
import Carbon.HIToolbox
setvbuf(stdout, nil, _IOLBF, 0)

/// Tell livesub about a setting change (it saves it for next time).
func emit(_ cmd: String, _ value: Any) {
    if let d = try? JSONSerialization.data(withJSONObject: ["cmd": cmd, "value": value]),
       let s = String(data: d, encoding: .utf8) { print(s) }
}

let GENRES: [(String, String)] = [("drama", "劇集"), ("anime", "動畫"), ("variety", "綜藝"), ("adult", "成人")]

let args = CommandLine.arguments
func argValue(_ name: String) -> String? {
    guard let i = args.firstIndex(of: name), i + 1 < args.count else { return nil }
    return args[i + 1]
}

final class DragView: NSView {
    var startMouse = NSPoint.zero
    var startOrigin = NSPoint.zero
    // Every click inside lands here (not on the labels), so the whole bar is draggable.
    override func hitTest(_ p: NSPoint) -> NSView? { super.hitTest(p) != nil ? self : nil }
    override func mouseDown(with e: NSEvent) {
        startMouse = NSEvent.mouseLocation
        startOrigin = window?.frame.origin ?? .zero
    }
    override func mouseDragged(with e: NSEvent) {
        let m = NSEvent.mouseLocation
        window?.setFrameOrigin(NSPoint(x: startOrigin.x + m.x - startMouse.x,
                                       y: startOrigin.y + m.y - startMouse.y))
    }
}

func makeLabel(color: NSColor) -> NSTextField {
    let l = NSTextField(wrappingLabelWithString: "")
    l.textColor = color
    l.alignment = .center
    l.maximumNumberOfLines = 2
    l.lineBreakMode = .byWordWrapping
    l.isSelectable = false
    let shadow = NSShadow()
    shadow.shadowColor = .black
    shadow.shadowBlurRadius = 3
    shadow.shadowOffset = NSSize(width: 0, height: -1)
    l.shadow = shadow
    return l
}

final class Controller: NSObject {
    var size = CGFloat(Double(argValue("--size") ?? "") ?? 30)
    var showJa = !args.contains("--no-ja")
    var hidden = false
    let guidePath = argValue("--guide")
    var genre = argValue("--genre") ?? "drama"
    var genreItems: [NSMenuItem] = []
    var fast = args.contains("--fast")
    var fastItem: NSMenuItem!

    let panel: NSPanel
    let bg = DragView()
    let zh = makeLabel(color: .white)
    let ja = makeLabel(color: NSColor(white: 0.85, alpha: 1))
    let statusItem = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    var hideTimer: Timer?
    var jaItem: NSMenuItem!
    var hideItem: NSMenuItem!
    var menu = NSMenu()

    override init() {
        panel = NSPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                        backing: .buffered, defer: false)
        super.init()
        panel.level = .screenSaver
        panel.collectionBehavior = [.canJoinAllSpaces, .fullScreenAuxiliary, .stationary]
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.hidesOnDeactivate = false
        panel.isFloatingPanel = true

        bg.wantsLayer = true
        bg.layer?.backgroundColor = NSColor(white: 0, alpha: 0.55).cgColor
        bg.layer?.cornerRadius = 12

        let stack = NSStackView(views: [zh, ja])
        stack.orientation = .vertical
        stack.alignment = .centerX
        stack.spacing = 4
        stack.translatesAutoresizingMaskIntoConstraints = false
        bg.addSubview(stack)
        NSLayoutConstraint.activate([
            stack.leadingAnchor.constraint(equalTo: bg.leadingAnchor, constant: 16),
            stack.trailingAnchor.constraint(equalTo: bg.trailingAnchor, constant: -16),
            stack.centerYAnchor.constraint(equalTo: bg.centerYAnchor),
        ])
        panel.contentView = bg

        applyLayout(resetPosition: true)
        buildMenu()
        show(zh: "livesub 啟動中…", ja: "上方選單列的字幕圖示有設定和使用說明")
        panel.orderFrontRegardless()
    }

    // MARK: layout
    func applyLayout(resetPosition: Bool = false) {
        let screen = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let w = min(1100, screen.width * 0.8)
        let h = size * 2.6 + (showJa ? size * 1.4 : 0) + 24
        zh.font = .systemFont(ofSize: size, weight: .semibold)
        ja.font = .systemFont(ofSize: size * 0.55, weight: .regular)
        zh.preferredMaxLayoutWidth = w - 32
        ja.preferredMaxLayoutWidth = w - 32
        ja.isHidden = !showJa
        var origin = panel.frame.origin
        if resetPosition { origin = NSPoint(x: screen.midX - w / 2, y: screen.minY + 50) }
        panel.setFrame(NSRect(origin: origin, size: NSSize(width: w, height: h)), display: true)
    }

    // MARK: menu bar
    func buildMenu() {
        if let b = statusItem.button {
            if let img = NSImage(systemSymbolName: "captions.bubble", accessibilityDescription: "livesub") {
                img.isTemplate = true
                b.image = img
            } else {
                b.title = "字"
            }
            b.toolTip = "livesub 即時字幕"
        }
        let m = NSMenu()
        m.addItem(withTitle: "livesub 即時字幕 · 執行中", action: nil, keyEquivalent: "").isEnabled = false
        m.addItem(withTitle: "隨時按 ⌃⌥S 打開這個選單", action: nil, keyEquivalent: "").isEnabled = false
        m.addItem(.separator())
        m.addItem(item("使用說明 User Guide", #selector(openGuide), "?"))
        m.addItem(.separator())
        m.addItem(item("字體放大", #selector(bigger), "+"))
        m.addItem(item("字體縮小", #selector(smaller), "-"))
        let genreMenu = NSMenu()
        for (key, name) in GENRES {
            let gi = item(name, #selector(pickGenre(_:)), "")
            gi.representedObject = key
            gi.state = key == genre ? .on : .off
            genreItems.append(gi)
            genreMenu.addItem(gi)
        }
        let genreRoot = NSMenuItem(title: "影片類型", action: nil, keyEquivalent: "")
        genreRoot.submenu = genreMenu
        m.addItem(genreRoot)
        m.addItem(.separator())
        fastItem = item("快速模式（字幕更快出現）", #selector(toggleFast), "f")
        fastItem.state = fast ? .on : .off
        m.addItem(fastItem)
        m.addItem(.separator())
        jaItem = item("顯示日文原文", #selector(toggleJa), "j")
        jaItem.state = showJa ? .on : .off
        m.addItem(jaItem)
        hideItem = item("暫時隱藏字幕", #selector(toggleHide), "h")
        m.addItem(hideItem)
        m.addItem(item("字幕位置重設", #selector(resetPosition), "r"))
        m.addItem(.separator())
        m.addItem(item("結束 livesub", #selector(quit), "q"))
        statusItem.menu = m
        statusItem.autosaveName = "livesub"   // remembers where you ⌘-drag the icon
        bg.menu = m                           // right-click the subtitle bar = same menu
        menu = m
    }

    func item(_ title: String, _ sel: Selector, _ key: String) -> NSMenuItem {
        let i = NSMenuItem(title: title, action: sel, keyEquivalent: key)
        i.target = self
        return i
    }

    @objc func openGuide() {
        if let p = guidePath, FileManager.default.fileExists(atPath: p) {
            NSWorkspace.shared.open(URL(fileURLWithPath: p))
        }
    }
    @objc func pickGenre(_ sender: NSMenuItem) {
        guard let key = sender.representedObject as? String else { return }
        genre = key
        for gi in genreItems { gi.state = (gi.representedObject as? String) == key ? .on : .off }
        emit("genre", key)
        show(zh: "影片類型：\(sender.title)", ja: "")
    }
    @objc func toggleFast() {
        fast.toggle()
        fastItem.state = fast ? .on : .off
        emit("fast", fast)
        show(zh: fast ? "快速模式：開" : "快速模式：關", ja: fast ? "字幕更快，偶爾句子會比較短" : "")
    }
    @objc func bigger() { size = min(60, size + 4); applyLayout(); emit("size", Int(size)) }
    @objc func smaller() { size = max(16, size - 4); applyLayout(); emit("size", Int(size)) }
    @objc func toggleJa() {
        showJa.toggle(); jaItem.state = showJa ? .on : .off; applyLayout(); emit("show_ja", showJa)
    }
    @objc func toggleHide() {
        hidden.toggle()
        hideItem.state = hidden ? .on : .off
        if hidden { panel.orderOut(nil) } else { panel.orderFrontRegardless() }
    }
    @objc func resetPosition() { applyLayout(resetPosition: true) }
    /// Open the menu next to the mouse (for when the menu bar icon is hidden by the notch).
    func popMenu() {
        if hidden { toggleHide() }
        bg.alphaValue = 1
        NSApp.activate(ignoringOtherApps: true)
        menu.popUp(positioning: nil, at: NSEvent.mouseLocation, in: nil)
    }

    @objc func quit() { NSApp.terminate(nil) }   // livesub notices and stops too

    // MARK: subtitles
    func show(zh z: String, ja j: String) {
        zh.stringValue = z
        ja.stringValue = j
        bg.alphaValue = 1
        hideTimer?.invalidate()
        let secs = max(4.0, Double(z.count) * 0.25 + 3)
        hideTimer = Timer.scheduledTimer(withTimeInterval: secs, repeats: false) { [weak self] _ in
            NSAnimationContext.runAnimationGroup { _ in self?.bg.animator().alphaValue = 0 }
        }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let controller = Controller()

// Global shortcut ⌃⌥S (Control + Option + S) opens the menu anywhere. No extra permission needed.
var hotKeyRef: EventHotKeyRef?
var hotKeySpec = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
InstallEventHandler(GetApplicationEventTarget(), { _, _, _ in
    DispatchQueue.main.async { controller.popMenu() }
    return noErr
}, 1, &hotKeySpec, nil, nil)
RegisterEventHotKey(UInt32(kVK_ANSI_S), UInt32(controlKey | optionKey),
                    EventHotKeyID(signature: OSType(0x4C56_5342), id: 1),
                    GetApplicationEventTarget(), 0, &hotKeyRef)

DispatchQueue.global().async {
    while let line = readLine() {
        guard let d = line.data(using: .utf8),
              let obj = (try? JSONSerialization.jsonObject(with: d)) as? [String: Any] else { continue }
        let z = obj["zh"] as? String ?? ""
        let j = obj["ja"] as? String ?? ""
        DispatchQueue.main.async { controller.show(zh: z, ja: j) }
    }
    DispatchQueue.main.async { NSApp.terminate(nil) }  // livesub stopped → close the bar
}

app.run()
