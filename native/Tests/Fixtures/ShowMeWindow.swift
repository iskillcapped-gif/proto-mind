// Opt-in replay probe. Shows only synthetic UI for a few seconds, without taking focus.
import AppKit

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
let screen = NSScreen.main!.visibleFrame
let panel = NSPanel(contentRect: NSRect(x: screen.maxX - 390, y: screen.minY + 24, width: 360, height: 174),
                    styleMask: [.titled,.nonactivatingPanel], backing:.buffered, defer:false)
panel.isReleasedWhenClosed = false
panel.hidesOnDeactivate = false
panel.title = "Proto-Mind · Show Me"
panel.backgroundColor = NSColor(srgbRed:0.06,green:0.12,blue:0.14,alpha:1)
let text = NSTextField(labelWithString:"Show Me")
text.textColor = .white
text.font = .systemFont(ofSize:23,weight:.semibold)
text.frame = NSRect(x:28,y:89,width:285,height:38)
panel.contentView?.addSubview(text)
let line = NSView(frame: NSRect(x:28,y:53,width:2,height:8))
line.wantsLayer = true
line.layer?.backgroundColor = NSColor(srgbRed:0.41,green:0.89,blue:0.79,alpha:1).cgColor
line.layer?.cornerRadius = 4
panel.contentView?.addSubview(line)
panel.orderFrontRegardless()
let start = Date()
_ = Timer.scheduledTimer(withTimeInterval:0.04,repeats:true) { _ in
  let t = Date().timeIntervalSince(start)
  line.setFrameSize(NSSize(width:2 + 300 * abs(sin(t)),height:8))
  if t > 9 { app.terminate(nil) }
}
app.run()
