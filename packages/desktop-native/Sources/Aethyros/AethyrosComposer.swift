import AppKit
import SwiftUI
import UniformTypeIdentifiers

/// The text of the composer and of an edited message: an AppKit text view, because SwiftUI's vertical TextField neither
/// scrolls inside itself nor tells Return from Shift+Return. Return sends; Shift+Return or Option+Return starts a new
/// line; Return while an input method is composing finishes the composition instead of sending. The field grows a line at
/// a time up to `maxLines`, reports its height so the dock can animate to it, and then scrolls inside itself.
struct ComposerField: NSViewRepresentable {
    @Binding var text: String
    @Binding var height: CGFloat
    var size: CGFloat = 16
    var color: NSColor
    var caret: NSColor
    var maxLines = 8
    /// Change it to put the caret in the field (the field also takes focus when it first appears).
    var focus = 0
    var submit: () -> Void
    var cancel: (() -> Void)? = nil
    /// Files pasted or dropped into the field: attached to the message instead of typed into it.
    var attach: (([URL]) -> Void)? = nil

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSScrollView()
        let view = AttachingTextView(frame: .zero)
        view.isVerticallyResizable = true
        view.isHorizontallyResizable = false
        view.autoresizingMask = [.width]
        view.minSize = .zero
        view.maxSize = NSSize(width: CGFloat.greatestFiniteMagnitude, height: .greatestFiniteMagnitude)
        view.textContainer?.widthTracksTextView = true
        view.textContainer?.containerSize = NSSize(width: 0, height: CGFloat.greatestFiniteMagnitude)
        scroll.documentView = view
        view.attach = { [weak coordinator = context.coordinator] urls in coordinator?.parent.attach?(urls) }
        scroll.drawsBackground = false
        scroll.borderType = .noBorder
        scroll.hasVerticalScroller = false
        scroll.hasHorizontalScroller = false
        scroll.autohidesScrollers = true
        scroll.scrollerStyle = .overlay
        scroll.scrollerKnobStyle = color.brightnessComponentSafe > 0.5 ? .light : .dark

        view.delegate = context.coordinator
        view.isRichText = false
        view.importsGraphics = false
        view.allowsUndo = true
        view.drawsBackground = false
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        view.textContainerInset = .zero
        view.textContainer?.lineFragmentPadding = 0
        style(view)
        view.string = text

        // The width changes while the dock widens; the text rewraps, so measure again.
        scroll.contentView.postsFrameChangedNotifications = true
        NotificationCenter.default.addObserver(context.coordinator, selector: #selector(Coordinator.resized(_:)),
                                               name: NSView.frameDidChangeNotification, object: scroll.contentView)
        context.coordinator.view = view
        DispatchQueue.main.async { context.coordinator.measure() }
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        let coordinator = context.coordinator
        coordinator.parent = self
        guard let view = coordinator.view else { return }
        style(view)
        // Set from outside (sent and cleared, a suggestion, a rewound message put back): never during a composition.
        if view.string != text && !view.hasMarkedText() {
            view.string = text
            view.setSelectedRange(NSRange(location: (text as NSString).length, length: 0))
            coordinator.measure()
        }
        if coordinator.focus != focus {
            coordinator.focus = focus
            DispatchQueue.main.async { view.window?.makeFirstResponder(view) }
        }
    }

    static func dismantleNSView(_ scroll: NSScrollView, coordinator: Coordinator) {
        NotificationCenter.default.removeObserver(coordinator)
    }

    private func style(_ view: NSTextView) {
        let font = NSFont.systemFont(ofSize: size)
        if view.font != font { view.font = font }
        if view.textColor != color { view.textColor = color }
        view.insertionPointColor = caret
        view.typingAttributes = [.font: font, .foregroundColor: color]
    }

    @MainActor final class Coordinator: NSObject, NSTextViewDelegate {
        var parent: ComposerField
        weak var view: NSTextView?
        /// Starts unset so the first update focuses the field.
        var focus = Int.min

        init(_ parent: ComposerField) { self.parent = parent }

        func textDidChange(_ notification: Notification) {
            guard let view else { return }
            parent.text = view.string
            measure()
        }

        func textView(_ textView: NSTextView, doCommandBy selector: Selector) -> Bool {
            if selector == #selector(NSResponder.insertNewline(_:)) {
                let flags = NSApp.currentEvent?.modifierFlags ?? []
                if flags.contains(.shift) || flags.contains(.option) {
                    textView.insertNewlineIgnoringFieldEditor(nil)
                    return true
                }
                if textView.hasMarkedText() { return false }
                parent.submit()
                return true
            }
            if selector == #selector(NSResponder.cancelOperation(_:)), let cancel = parent.cancel {
                cancel()
                return true
            }
            return false
        }

        @objc func resized(_ notification: Notification) { measure() }

        /// The text's height, one line at least and `maxLines` at most; past that the field scrolls.
        func measure() {
            guard let view, let manager = view.layoutManager, let container = view.textContainer else { return }
            manager.ensureLayout(for: container)
            let line = manager.defaultLineHeight(for: view.font ?? .systemFont(ofSize: parent.size))
            let used = manager.usedRect(for: container).height
            let limit = ceil(line * CGFloat(parent.maxLines))
            let target = min(max(line, ceil(used)), limit)
            // The scroller only once the text runs past the limit; an overlay knob otherwise flashes beside one line.
            let overflows = used > limit + 0.5
            if view.enclosingScrollView?.hasVerticalScroller != overflows { view.enclosingScrollView?.hasVerticalScroller = overflows }
            guard abs(parent.height - target) > 0.5 else { return }
            let height = parent.$height
            DispatchQueue.main.async { height.wrappedValue = target }
        }
    }
}

/// The composer's text view: files or an image pasted or dropped become attachments; text pastes as text.
final class AttachingTextView: NSTextView {
    var attach: (([URL]) -> Void)?

    /// Image data as well as files: a plain text view accepts only text and file names by default.
    static let attachmentTypes: [NSPasteboard.PasteboardType] = [.fileURL, .png, .tiff, .URL,
        NSPasteboard.PasteboardType(UTType.jpeg.identifier), NSPasteboard.PasteboardType(UTType.gif.identifier),
        NSPasteboard.PasteboardType(UTType.heic.identifier), NSPasteboard.PasteboardType(UTType.webP.identifier)]

    override var readablePasteboardTypes: [NSPasteboard.PasteboardType] {
        super.readablePasteboardTypes + Self.attachmentTypes.filter { !super.readablePasteboardTypes.contains($0) }
    }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        registerForDraggedTypes(registeredDraggedTypes + Self.attachmentTypes.filter { !registeredDraggedTypes.contains($0) })
    }

    private func files(_ pasteboard: NSPasteboard) -> [URL]? {
        guard attach != nil, ComposerAttachment.holdsAttachment(pasteboard) else { return nil }
        let urls = ComposerAttachment.from(pasteboard)
        return urls.isEmpty ? nil : urls
    }

    override func paste(_ sender: Any?) {
        if let urls = files(.general) { attach?(urls) } else { super.paste(sender) }
    }

    override func pasteAsPlainText(_ sender: Any?) {
        if let urls = files(.general) { attach?(urls) } else { super.pasteAsPlainText(sender) }
    }

    override func validateUserInterfaceItem(_ item: NSValidatedUserInterfaceItem) -> Bool {
        if item.action == #selector(paste(_:)), attach != nil, ComposerAttachment.holdsAttachment(.general) { return true }
        return super.validateUserInterfaceItem(item)
    }

    override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
        if attach != nil, ComposerAttachment.holdsAttachment(sender.draggingPasteboard) { return .copy }
        return super.draggingEntered(sender)
    }

    override func draggingUpdated(_ sender: NSDraggingInfo) -> NSDragOperation {
        if attach != nil, ComposerAttachment.holdsAttachment(sender.draggingPasteboard) { return .copy }
        return super.draggingUpdated(sender)
    }

    override func prepareForDragOperation(_ sender: NSDraggingInfo) -> Bool {
        if attach != nil, ComposerAttachment.holdsAttachment(sender.draggingPasteboard) { return true }
        return super.prepareForDragOperation(sender)
    }

    override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
        if let urls = files(sender.draggingPasteboard) { attach?(urls); return true }
        return super.performDragOperation(sender)
    }
}

private extension NSColor {
    /// Brightness of any colour, converting to sRGB first (catalog colours have no brightness of their own).
    var brightnessComponentSafe: CGFloat { usingColorSpace(.sRGB)?.brightnessComponent ?? 0 }
}
