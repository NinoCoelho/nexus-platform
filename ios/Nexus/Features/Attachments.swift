// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import SwiftUI
import PhotosUI
import UniformTypeIdentifiers
import UIKit

// Attachment staging for the composer. The flow mirrors the web UI: the
// user stages files here, they are uploaded to the vault when the turn is
// sent, and the outgoing message references them by vault path.

/// One media item handed back by the library picker: raw bytes plus the
/// original filename/mime when the provider knows them. `Staging` decides
/// the staging/normalization from here.
struct PickedMedia {
    var name: String?
    var data: Data
}


enum AttachmentSource: String {
    case camera = "camera"
    case library = "library"
    case paste = "paste"
    case files = "files"
}



/// Shared NSItemProvider → PickedMedia loader for pasteboard and picker
/// providers. Consumes the first media UTI each provider offers; fileURL-
/// only providers (Files-app Copy of arbitrary typeless files) are left
/// out by the callers' filters.
enum PasteboardLoader {
    static func load(_ providers: [NSItemProvider]) async -> [PickedMedia] {
        var picked: [PickedMedia] = []
        for provider in providers {
            let preferred: String
            let isMovie = provider.hasItemConformingToTypeIdentifier(UTType.movie.identifier)
            let isImage = provider.hasItemConformingToTypeIdentifier(UTType.image.identifier)
            if isMovie { preferred = UTType.movie.identifier }
            else if isImage { preferred = UTType.image.identifier }
            else { continue }
            if let data = try? await loadProviderData(provider, uti: preferred) {
                if data.count <= PhotoLibraryPicker.maxBytes {
                    picked.append(PickedMedia(name: provider.suggestedName, data: data))
                }
            }
        }
        return picked
    }

    static func loadProviderData(
        _ provider: NSItemProvider,
        uti: String
    ) async throws -> Data {
        try await withCheckedThrowingContinuation { cont in
            _ = provider.loadDataRepresentation(forTypeIdentifier: uti) { data, err in
                if let data {
                    cont.resume(returning: data)
                } else {
                    cont.resume(
                        throwing: err ?? NSError(
                            domain: "PasteboardLoader", code: 1,
                            userInfo: [NSLocalizedDescriptionKey: "No media data"]
                        )
                    )
                }
            }
        }
    }
}

/// PHPickerViewController wrapper for the photo library (multiple images).
/// Used instead of SwiftUI's PhotosPicker so the library can live inside
/// the attach Menu — PhotosPicker refuses to present from a menu item.
struct PhotoLibraryPicker: UIViewControllerRepresentable {
    var limit = 8
    var onPicked: ([PickedMedia]) -> Void
    var onOversized: (String) -> Void = { _ in }
    var onCancel: () -> Void

    /// Memory ceiling for a single library pick (~5 min of 1080p).
    nonisolated static let maxBytes = 300 * 1024 * 1024

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIViewController(context: Context) -> PHPickerViewController {
        var config = PHPickerConfiguration()
        config.selectionLimit = limit
        // Photos *and* videos — a library filter of `.images` alone made
        // filmed clips invisible in the picker.
        config.filter = .any(of: [.images, .videos])
        let picker = PHPickerViewController(configuration: config)
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ uiViewController: PHPickerViewController, context: Context) {}

    final class Coordinator: NSObject, PHPickerViewControllerDelegate {
        let parent: PhotoLibraryPicker
        init(_ parent: PhotoLibraryPicker) { self.parent = parent }

        func picker(_ picker: PHPickerViewController, didFinishPicking results: [PHPickerResult]) {
            let providers = results.map(\.itemProvider)
            guard !providers.isEmpty else {
                parent.onCancel()
                return
            }
            let parent = self.parent
            Task { @MainActor in
                var picked: [PickedMedia] = []
                // Ordered as the user selected them. Movies load from
                // their own UTI — images and videos are registered
                // under different type identifiers.
                for provider in providers {
                    let isMovie = provider.hasItemConformingToTypeIdentifier(UTType.movie.identifier)
                    let uti = isMovie ? UTType.movie.identifier : UTType.image.identifier
                    if let data = try? await PasteboardLoader.loadProviderData(provider, uti: uti) {
                        // Memory guard: a multi-GB 4K film staged as Data
                        // will jetsam the app — skip oversized picks and
                        // let the caller surface a message.
                        if data.count > PhotoLibraryPicker.maxBytes {
                            parent.onOversized(provider.suggestedName ?? "media")
                            continue
                        }
                        picked.append(PickedMedia(name: provider.suggestedName, data: data))
                    }
                }
                parent.onPicked(picked)
            }
        }
    }
}

/// UIImagePickerController wrapper for the camera source — SwiftUI's
/// PhotosPicker can't capture.
struct CameraPicker: UIViewControllerRepresentable {
    var onPicked: (Data) -> Void
    var onCancel: () -> Void

    func makeCoordinator() -> Coordinator { Coordinator(self) }

    func makeUIViewController(context: Context) -> UIImagePickerController {
        let picker = UIImagePickerController()
        picker.sourceType = UIImagePickerController.isSourceTypeAvailable(.camera) ? .camera : .photoLibrary
        picker.mediaTypes = ["public.image"]
        picker.delegate = context.coordinator
        return picker
    }

    func updateUIViewController(_ uiViewController: UIImagePickerController, context: Context) {}

    final class Coordinator: NSObject, UIImagePickerControllerDelegate, UINavigationControllerDelegate {
        let parent: CameraPicker
        init(_ parent: CameraPicker) { self.parent = parent }

        func imagePickerController(
            _ picker: UIImagePickerController,
            didFinishPickingMediaWithInfo info: [UIImagePickerController.InfoKey: Any]
        ) {
            if let image = info[.originalImage] as? UIImage,
               let data = image.jpegData(compressionQuality: 1.0) {
                parent.onPicked(data)
            } else {
                parent.onCancel()
            }
        }

        func imagePickerControllerDidCancel(_ picker: UIImagePickerController) {
            parent.onCancel()
        }
    }
}
