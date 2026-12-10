#if AETHYROS_DIAGNOSTICS
import AppKit
import Foundation

@MainActor enum AethyrosDiagnostics {
    static let environment = ProcessInfo.processInfo.environment
    static let clock = ContinuousClock()
    static let begin = clock.now

    static func report(_ key: String, _ detail: String = "") {
        let seconds = begin.duration(to: clock.now).components
        let milliseconds = Double(seconds.seconds) * 1000 + Double(seconds.attoseconds) / 1e15
        let line = "AETHYROS_\(key) \(String(format: "%.2f", milliseconds)) \(detail)\n"
        try? FileHandle.standardOutput.write(contentsOf: Data(line.utf8))
    }

    static func capture(_ window: NSWindow, prefix: String = "frame") async {
        guard let destination = environment["AETHYROS_QA_CAPTURE_DIR"], environment["XDG_DATA_HOME"] != nil else { return }
        for frame in 0..<6 {
            try? await Task.sleep(for: .milliseconds(frame == 0 ? 600 : 125))
            guard !Task.isCancelled else { return }
            guard let view = (window.attachedSheet ?? window).contentView,
                  let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return }
            view.cacheDisplay(in: view.bounds, to: bitmap)
            guard let png = bitmap.representation(using: .png, properties: [:]) else { return }
            let file = URL(filePath: destination).appending(path: "\(prefix)-\(frame).png")
            do { try png.write(to: file) } catch { return }
        }
        report("CAPTURED")
    }

    static func run(_ store: SessionStore) async {
        if let n = environment["AETHYROS_BENCHMARK_ROWS"].flatMap(Int.init), n > 0 {
            store.messages = (0..<n).map { index in
                let turn = index / 2
                return TranscriptRow(id: "sample-\(index)", kind: index.isMultiple(of: 2) ? .user : .assistant,
                                     title: "", detail: index.isMultiple(of: 2) ? "Question \(turn)" : "Answer \(turn): a short response with useful details.", status: "")
            }
            return
        }
        guard let workspace = environment["AETHYROS_SMOKE_WORKSPACE"], let prompt = environment["AETHYROS_SMOKE_PROMPT"],
              let expected = environment["AETHYROS_SMOKE_EXPECTED"], let model = environment["AETHYROS_SMOKE_MODEL"],
              environment["XDG_DATA_HOME"] != nil else { return }
        store.setWorkspace(workspace)
        store.model = ModelReference(providerID: "halo-fixture", modelID: model)
        store.input = prompt
        await store.send()
        guard let id = store.selectedID else { report("SMOKE_FAILED", store.error ?? "no session"); return }
        var partial = false
        for _ in 0..<300 {
            if !partial, store.messages.contains(where: { $0.kind == .assistant && !$0.detail.isEmpty && expected.hasPrefix($0.detail) && $0.detail != expected }) {
                partial = true
                report("SMOKE_PARTIAL")
            }
            if store.messages.contains(where: { $0.kind == .assistant && $0.detail.contains(expected) }) {
                report("SMOKE_PASSED", "session=\(id) rows=\(store.messages.count) partial=\(partial)")
                return
            }
            try? await Task.sleep(for: .milliseconds(100))
        }
        report("SMOKE_FAILED", store.error ?? "no assistant response")
    }

    static func scroll(_ view: NSScrollView, table: NSTableView) async {
        guard environment["AETHYROS_BENCHMARK_ROWS"] != nil else { return }
        var intervals = [Double]()
        let samples = 100
        var previous = clock.now
        let span = max(0, table.bounds.height - view.contentSize.height)
        for frame in 0..<samples {
            try? await Task.sleep(for: .milliseconds(16))
            let now = clock.now
            let delta = previous.duration(to: now).components
            intervals.append(Double(delta.seconds) * 1000 + Double(delta.attoseconds) / 1e15)
            previous = now
            let position = (1 - cos(Double(frame) / Double(samples - 1) * .pi)) / 2
            view.contentView.scroll(to: NSPoint(x: 0, y: span * position))
            view.reflectScrolledClipView(view.contentView)
            table.displayIfNeeded()
        }
        let sorted = intervals.sorted()
        report("SCROLL", "frames=\(intervals.count) p50=\(String(format: "%.2f", sorted[50])) p95=\(String(format: "%.2f", sorted[94])) span=\(Int(span))")
    }
}
#endif
