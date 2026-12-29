// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import Foundation
import ImageIO
import UIKit
import UniformTypeIdentifiers

/// One file staged in the composer, not yet uploaded. Held in memory; the
/// upload happens as part of ``send()`` in ChatView.
struct StagedAttachment: Identifiable {
    let id = UUID()
    var name: String
    var mimeType: String
    var data: Data
    /// JPEG/PNG thumbnail for chips; nil for non-image parts.
    var thumbnail: UIImage?

    var icon: String {
        mimeType.hasPrefix("image/") ? "photo"
            : mimeType.hasPrefix("audio/") ? "waveform"
            : mimeType.hasPrefix("video/") ? "video"
            : "doc"
    }
}

/// Image normalization: fit inside a 1920px box (aspect preserved) and
/// re-encode JPEG 0.85, so camera-sized photos cost a few hundred KB on the
/// Tailscale link instead of tens of MB — matching what the web client
/// asks the Capacitor camera to do natively.
enum ImageOps {
    static let maxEdge: CGFloat = 1920
    static let quality: CGFloat = 0.85

    /// Returns re-encoded JPEG data, or `data` unchanged when it can't be
    /// decoded (e.g. a non-image slipped in) — the server sniffs mimes and
    /// handles documents generically.
    static func normalize(_ data: Data) -> Data {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let image = CGImageSourceCreateThumbnailAtIndex(source, 0, thumbnailOptions as CFDictionary) else {
            return data
        }
        let out = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(out, UTType.jpeg.identifier as CFString, 1, nil) else {
            return data
        }
        CGImageDestinationAddImage(dest, image, jpegProperties as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { return data }
        return out as Data
    }

    private static let thumbnailOptions: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceShouldCacheImmediately: true,
        kCGImageSourceThumbnailMaxPixelSize: Int(maxEdge),
    ]

    private static let jpegProperties: [CFString: Any] = [
        kCGImageDestinationLossyCompressionQuality: quality,
    ]

    /// Small thumbnail for a composer chip.
    static func chipThumbnail(_ data: Data, maxEdge: CGFloat = 96) -> UIImage? {
        guard let source = CGImageSourceCreateWithData(data as CFData, nil),
              let img = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                  kCGImageSourceCreateThumbnailFromImageAlways: true,
                  kCGImageSourceThumbnailMaxPixelSize: Int(maxEdge),
              ] as CFDictionary) else { return nil }
        return UIImage(cgImage: img)
    }
}

enum Staging {
    /// Build a staged attachment: images are normalized (JPEG ≤1920px) with
    /// a chip thumbnail; everything else passes through untouched.
    static func attachment(name rawName: String, data: Data) -> StagedAttachment {
        let type = UTType(filenameExtension: (rawName as NSString).pathExtension) ?? .data
        if type.conforms(to: .image) {
            let normalized = ImageOps.normalize(data)
            let base = rawName.isEmpty || !rawName.contains(".") ? "photo" : (rawName as NSString).deletingPathExtension
            return StagedAttachment(
                name: base.isEmpty ? "photo.jpg" : "\(base).jpg",
                mimeType: "image/jpeg",
                data: normalized,
                thumbnail: ImageOps.chipThumbnail(normalized)
            )
        }
        return StagedAttachment(
            name: rawName.isEmpty ? "file" : rawName,
            mimeType: type.preferredMIMEType ?? "application/octet-stream",
            data: data,
            thumbnail: nil
        )
    }

    /// Timestamped photo name matching the web client's convention.
    static func photoName() -> String {
        let stamp = ISO8601DateFormatter().string(from: Date())
            .replacingOccurrences(of: ":", with: "-")
            .replacingOccurrences(of: "+", with: "z")
        return "photo-\(stamp).jpg"
    }

    /// Server-side classification of the attachment mime (image / audio /
    /// document) — used for optimistic display only; the chat route
    /// re-classifies on its own.
    static func contentKind(mime: String) -> String {
        mime.hasPrefix("image/") ? "image"
            : mime.hasPrefix("audio/") ? "audio"
            : "document"
    }
}
