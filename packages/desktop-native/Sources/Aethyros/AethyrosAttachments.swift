import AppKit
import QuickLookThumbnailing
import SwiftUI
import UniformTypeIdentifiers

/// A file attached to the next message. The worker gets it with the message: the engine reads text files,
/// lists folders, and hands images and PDFs to the model. Pasted images are saved under ~/.aethyros/attachments first.
struct ComposerAttachment: Identifiable, Equatable {
    enum Kind { case image, pdf, folder, text, other }
    let id = UUID()
    let url: URL
    let name: String
    let size: Int64?
    let kind: Kind
    var thumbnail: NSImage?

    static func == (a: Self, b: Self) -> Bool { a.id == b.id && (a.thumbnail == nil) == (b.thumbnail == nil) }

    init(url: URL) {
        self.url = url
        name = url.lastPathComponent
        let values = try? url.resourceValues(forKeys: [.isDirectoryKey, .fileSizeKey, .contentTypeKey])
        size = values?.fileSize.map(Int64.init)
        if values?.isDirectory == true { kind = .folder }
        else if let type = values?.contentType ?? UTType(filenameExtension: url.pathExtension) {
            kind = type.conforms(to: .image) ? .image : type.conforms(to: .pdf) ? .pdf
                 : type.conforms(to: .text) || type.conforms(to: .sourceCode) || type.conforms(to: .json) ? .text : .other
        } else { kind = .other }
    }

    var symbol: String {
        switch kind {
        case .image: return "photo"
        case .pdf: return "doc.richtext"
        case .folder: return "folder"
        case .text: return "doc.text"
        case .other: return "doc"
        }
    }

    var sizeText: String? {
        guard let size, kind != .folder else { return kind == .folder ? "Folder" : nil }
        return ByteCountFormatter.string(fromByteCount: size, countStyle: .file)
    }

    /// A preview: Quick Look's thumbnail (the image itself, a PDF's first page), else the file's icon.
    static func thumbnail(for url: URL, size: CGFloat = 112) async -> NSImage {
        let request = QLThumbnailGenerator.Request(fileAt: url, size: CGSize(width: size, height: size),
                                                   scale: NSScreen.main?.backingScaleFactor ?? 2, representationTypes: .thumbnail)
        if let image = try? await QLThumbnailGenerator.shared.generateBestRepresentation(for: request) {
            return image.nsImage
        }
        return NSWorkspace.shared.icon(forFile: url.path(percentEncoded: false))
    }

    /// An image from the pasteboard, saved so the worker can read it.
    static func save(_ image: NSImage) -> URL? {
        guard let tiff = image.tiffRepresentation, let bitmap = NSBitmapImageRep(data: tiff),
              let png = bitmap.representation(using: .png, properties: [:]) else { return nil }
        let folder = AethyrosProviders.root.appending(path: "attachments")
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
        let stamp = Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false)).replacingOccurrences(of: ":", with: "")
        let url = folder.appending(path: "Pasted \(stamp) \(UUID().uuidString.prefix(4)).png")
        return (try? png.write(to: url)) != nil ? url : nil
    }

    /// Raw image bytes (a PNG, JPEG, GIF, WebP or HEIC kept as it is; anything else converted to PNG), saved so the
    /// worker can read them.
    static func save(data: Data, type: UTType?) -> URL? {
        let keep: [UTType] = [.png, .jpeg, .gif, .webP, .heic]
        if let type, let ext = keep.first(where: { type.conforms(to: $0) })?.preferredFilenameExtension {
            let folder = AethyrosProviders.root.appending(path: "attachments")
            try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let stamp = Date().formatted(.iso8601.year().month().day().time(includingFractionalSeconds: false)).replacingOccurrences(of: ":", with: "")
            let url = folder.appending(path: "Image \(stamp) \(UUID().uuidString.prefix(4)).\(ext)")
            return (try? data.write(to: url)) != nil ? url : nil
        }
        return NSImage(data: data).flatMap { save($0) }
    }

    /// What the composer accepts by drag and drop.
    static let dropTypes: [UTType] = [.fileURL, .image, .png, .jpeg, .tiff, .gif, .heic, .webP, .url]

    /// Files from a pasteboard (paste, or a drop on the text): file URLs; else image data, in the richest form offered.
    @MainActor static func from(_ pasteboard: NSPasteboard) -> [URL] {
        if let urls = pasteboard.readObjects(forClasses: [NSURL.self], options: [.urlReadingFileURLsOnly: true]) as? [URL], !urls.isEmpty {
            return urls
        }
        for type in [UTType.png, .jpeg, .gif, .webP, .heic] {
            if let data = pasteboard.data(forType: NSPasteboard.PasteboardType(type.identifier)), let url = save(data: data, type: type) { return [url] }
        }
        if let image = NSImage(pasteboard: pasteboard), let url = save(image) { return [url] }
        return []
    }

    /// Whether a pasteboard holds an image or files rather than text to type: an image copied from a browser or a
    /// screenshot comes with no text or only its address; text copied from a document comes with rich text.
    @MainActor static func holdsAttachment(_ pasteboard: NSPasteboard) -> Bool {
        let types = pasteboard.types ?? []
        if types.contains(.fileURL) { return true }
        let image = types.contains(.png) || types.contains(.tiff)
            || types.contains(NSPasteboard.PasteboardType(UTType.jpeg.identifier)) || types.contains(NSPasteboard.PasteboardType(UTType.gif.identifier))
        guard image else { return false }
        if types.contains(.rtf) || types.contains(.rtfd) { return false }
        guard let text = pasteboard.string(forType: .string)?.trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty else { return true }
        // Only an address (the image's own URL) comes with it.
        return !text.contains(" ") && !text.contains("\n") && (text.hasPrefix("http") || text.hasPrefix("file:") || text.hasPrefix("/"))
    }

    /// Files from a drop on the composer: file URLs, images as data or as promised files, in the order dropped.
    @MainActor static func from(_ providers: [NSItemProvider]) async -> [URL] {
        var urls: [URL] = []
        for provider in providers {
            if provider.hasItemConformingToTypeIdentifier(UTType.fileURL.identifier),
               let url = await withCheckedContinuation({ (done: CheckedContinuation<URL?, Never>) in
                   _ = provider.loadObject(ofClass: URL.self) { url, _ in done.resume(returning: url?.isFileURL == true ? url : nil) }
               }) {
                urls.append(url)
                continue
            }
            let types = [UTType.png, .jpeg, .gif, .webP, .heic, .tiff, .image]
            guard let type = types.first(where: { provider.hasItemConformingToTypeIdentifier($0.identifier) }) else { continue }
            let data = await withCheckedContinuation { (done: CheckedContinuation<Data?, Never>) in
                _ = provider.loadDataRepresentation(forTypeIdentifier: type.identifier) { data, _ in done.resume(returning: data) }
            }
            if let data, let url = save(data: data, type: type) { urls.append(url) }
        }
        return urls
    }
}

/// The attachments in the composer: thumbnails for images and PDFs, a chip with name and size for other files; each
/// can be removed. They slide in as they are added.
struct AttachmentStrip: View {
    @Binding var items: [ComposerAttachment]
    let palette: AethyrosPalette
    let fg: Color
    let well: Color
    let reduced: Bool
    @State private var hovered: UUID?

    var body: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 8) {
                ForEach(items) { item in
                    tile(item)
                        .transition(reduced ? .opacity : .asymmetric(insertion: .scale(scale: 0.6, anchor: .bottomLeading).combined(with: .opacity),
                                                                     removal: .scale(scale: 0.8).combined(with: .opacity)))
                }
            }
            .padding(.horizontal, 16).padding(.top, 12).padding(.bottom, 2)
        }
        .scrollIndicators(.never)
        .animation(AethyrosMotion.or(AethyrosMotion.open, reduced: reduced), value: items)
    }

    @ViewBuilder private func tile(_ item: ComposerAttachment) -> some View {
        let visual = item.kind == .image || item.kind == .pdf
        ZStack(alignment: .topTrailing) {
            Group {
                if visual {
                    ZStack {
                        RoundedRectangle(cornerRadius: 12, style: .continuous).fill(well)
                        if let image = item.thumbnail {
                            Image(nsImage: image).resizable().aspectRatio(contentMode: .fill)
                                .frame(width: 58, height: 58).clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                                .transition(.opacity)
                        } else {
                            Image(systemName: item.symbol).font(.system(size: 16)).foregroundStyle(fg.opacity(0.45))
                        }
                        if item.kind == .pdf {
                            Text("PDF").font(.system(size: 8.5, weight: .heavy)).foregroundStyle(.white)
                                .padding(.horizontal, 4).frame(height: 13).background(Capsule().fill(palette.alert.opacity(0.9)))
                                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .bottomLeading).padding(4)
                        }
                    }
                    .frame(width: 58, height: 58)
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(fg.opacity(0.1), lineWidth: 1))
                } else {
                    HStack(spacing: 8) {
                        Group {
                            if let image = item.thumbnail { Image(nsImage: image).resizable().aspectRatio(contentMode: .fit) }
                            else { Image(systemName: item.symbol).font(.system(size: 14)).foregroundStyle(palette.gold) }
                        }
                        .frame(width: 28, height: 28)
                        VStack(alignment: .leading, spacing: 1) {
                            Text(item.name).font(AethyrosFont.font(12, .medium)).foregroundStyle(fg.opacity(0.88)).lineLimit(1).truncationMode(.middle)
                            if let size = item.sizeText { Text(size).font(AethyrosFont.font(10.5)).foregroundStyle(fg.opacity(0.45)) }
                        }
                        .frame(maxWidth: 150, alignment: .leading)
                    }
                    .padding(.leading, 8).padding(.trailing, 12).frame(height: 58)
                    .background(RoundedRectangle(cornerRadius: 12, style: .continuous).fill(well))
                    .overlay(RoundedRectangle(cornerRadius: 12, style: .continuous).strokeBorder(fg.opacity(0.1), lineWidth: 1))
                }
            }
            .help(item.url.path(percentEncoded: false))
            Button { items.removeAll { $0.id == item.id } } label: {
                Image(systemName: "xmark").font(.system(size: 7.5, weight: .heavy)).foregroundStyle(palette.dark ? Color(hex: 0x16181B) : .white)
                    .frame(width: 17, height: 17).background(Circle().fill(fg.opacity(0.85)))
                    .shadow(color: .black.opacity(0.2), radius: 3, y: 1)
            }
            .buttonStyle(.plain)
            .offset(x: 6, y: -6)
            .opacity(hovered == item.id ? 1 : 0)
            .accessibilityLabel("Remove \(item.name)")
        }
        .onHover { inside in withAnimation(AethyrosMotion.hover) { hovered = inside ? item.id : (hovered == item.id ? nil : hovered) } }
        .task(id: item.id) {
            guard item.thumbnail == nil else { return }
            let image = await ComposerAttachment.thumbnail(for: item.url)
            if let index = items.firstIndex(where: { $0.id == item.id }) { withAnimation(.easeOut(duration: 0.2)) { items[index].thumbnail = image } }
        }
    }
}

/// The files a sent message carried, under its bubble.
struct SentAttachments: View {
    let paths: [String]
    let palette: AethyrosPalette
    @State private var thumbs: [String: NSImage] = [:]

    var body: some View {
        HStack(spacing: 6) {
            ForEach(paths, id: \.self) { path in
                let url = URL(fileURLWithPath: path)
                let item = ComposerAttachment(url: url)
                Button { NSWorkspace.shared.activateFileViewerSelecting([url]) } label: {
                    HStack(spacing: 6) {
                        if let image = thumbs[path] {
                            Image(nsImage: image).resizable().aspectRatio(contentMode: item.kind == .image ? .fill : .fit)
                                .frame(width: item.kind == .image ? 34 : 20, height: item.kind == .image ? 34 : 20)
                                .clipShape(RoundedRectangle(cornerRadius: 7, style: .continuous))
                        } else {
                            Image(systemName: item.symbol).font(.system(size: 11)).foregroundStyle(palette.gold)
                        }
                        if item.kind != .image {
                            Text(item.name).font(AethyrosFont.font(11.5, .medium)).foregroundStyle(palette.muted).lineLimit(1).truncationMode(.middle)
                                .frame(maxWidth: 140)
                        }
                    }
                    .padding(item.kind == .image ? 0 : 6).padding(.horizontal, item.kind == .image ? 0 : 3)
                    .background(RoundedRectangle(cornerRadius: 9, style: .continuous).fill(palette.chip.opacity(0.8)))
                }
                .buttonStyle(.plain)
                .help("Show \(item.name) in Finder")
                .task(id: path) { thumbs[path] = await ComposerAttachment.thumbnail(for: url, size: 68) }
            }
        }
    }
}
