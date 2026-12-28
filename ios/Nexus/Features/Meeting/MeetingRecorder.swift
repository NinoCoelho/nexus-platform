// Copyright © 2026 Idemir Dias Coelho.
// Licensed under the Nexus Community License 1.0.
// See LICENSE for details.
// Commercial use requires a separate license.

import AVFoundation

/// Microphone -> PCM16 mono 16 kHz chunks, running with the app in the background
/// (`UIBackgroundModes: audio`). `Voice.swift` records to an m4a file, which cannot be streamed.
final class MeetingRecorder: MeetingAudioSource {
    private var engine = AVAudioEngine()
    private var observers: [NSObjectProtocol] = []
    private var onPCM: ((Data) -> Void)?
    private var onPaused: ((Bool) -> Void)?

    func requestPermission() async -> Bool { await AVAudioApplication.requestRecordPermission() }

    func start(onPCM: @escaping (Data) -> Void, onPaused: @escaping (Bool) -> Void) throws {
        self.onPCM = onPCM
        self.onPaused = onPaused
        try run()
        let nc = NotificationCenter.default
        // A phone call or Siri takes the microphone and gives it back afterwards.
        observers.append(nc.addObserver(forName: AVAudioSession.interruptionNotification, object: nil, queue: .main) { [weak self] n in
            guard let raw = n.userInfo?[AVAudioSessionInterruptionTypeKey] as? UInt,
                  let type = AVAudioSession.InterruptionType(rawValue: raw) else { return }
            if type == .began { self?.halt(); self?.onPaused?(true) } else { self?.resume() }
        })
        // Headset plugged/unplugged or another recorder changed the session: the engine stops by itself.
        observers.append(nc.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { [weak self] n in
            guard let self, (n.object as? AVAudioEngine) === self.engine else { return }
            self.resume()
        })
    }

    /// Also called when the app comes back to the foreground: iOS may refuse to resume in the background.
    func resume() {
        guard onPCM != nil, !engine.isRunning else { return }
        halt()
        do { try run(); onPaused?(false) } catch { onPaused?(true) }
    }

    func stop() {
        guard onPCM != nil else { return }
        observers.forEach(NotificationCenter.default.removeObserver)
        observers = []
        onPCM = nil
        onPaused = nil
        halt()
        try? AVAudioSession.sharedInstance().setActive(false, options: .notifyOthersOnDeactivation)
    }

    private func halt() {
        engine.inputNode.removeTap(onBus: 0)
        engine.stop()
    }

    private func run() throws {
        let session = AVAudioSession.sharedInstance()
        try session.setCategory(.playAndRecord, mode: .default, options: [.defaultToSpeaker, .allowBluetoothA2DP])
        try session.setActive(true)
        engine = AVAudioEngine()
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0, format.channelCount > 0, let encoder = PCMEncoder(from: format), let onPCM else {
            throw MeetingAudioError.unavailable
        }
        input.installTap(onBus: 0, bufferSize: AVAudioFrameCount(format.sampleRate / 10), format: format) { buffer, _ in
            let data = encoder.encode(buffer)
            if !data.isEmpty { onPCM(data) }
        }
        engine.prepare()
        do { try engine.start() } catch { input.removeTap(onBus: 0); throw error }
    }
}

enum MeetingAudioError: Error { case unavailable }

/// Resamples whatever the hardware delivers to PCM16 LE mono 16 kHz.
final class PCMEncoder {
    private let converter: AVAudioConverter
    private let output: AVAudioFormat

    init?(from input: AVAudioFormat) {
        guard let out = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: Double(MeetingWire.sampleRate), channels: 1, interleaved: true),
              let converter = AVAudioConverter(from: input, to: out) else { return nil }
        self.converter = converter
        output = out
    }

    func encode(_ buffer: AVAudioPCMBuffer) -> Data {
        let capacity = AVAudioFrameCount(Double(buffer.frameLength) * output.sampleRate / buffer.format.sampleRate) + 32
        guard let out = AVAudioPCMBuffer(pcmFormat: output, frameCapacity: capacity) else { return Data() }
        var fed = false
        var error: NSError?
        converter.convert(to: out, error: &error) { _, status in
            status.pointee = fed ? .noDataNow : .haveData
            if fed { return nil }
            fed = true
            return buffer
        }
        guard error == nil, let samples = out.int16ChannelData else { return Data() }
        return Data(bytes: samples[0], count: Int(out.frameLength) * 2)
    }
}
