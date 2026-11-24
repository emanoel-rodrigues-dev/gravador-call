import Foundation
import AppKit
import AVFoundation
import ScreenCaptureKit
import CoreMedia
import CoreGraphics

final class VoiceTimelineTracker: @unchecked Sendable {
    private let lock = NSLock()
    private var startTime: Double?
    private var micActiveSeconds = Set<Int>()
    private var sysActiveSeconds = Set<Int>()
    private var liveMicPeak: Float = 0
    private var liveSysPeak: Float = 0
    let threshold: Float

    init(threshold: Float = 0.015) {
        self.threshold = threshold
    }

    func inspect(_ sampleBuffer: CMSampleBuffer, isMic: Bool) {
        guard CMSampleBufferDataIsReady(sampleBuffer) else { return }
        let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer).seconds
        guard pts.isFinite else { return }

        var peak: Float = 0
        if let block = CMSampleBufferGetDataBuffer(sampleBuffer) {
            var length = 0
            var ptr: UnsafeMutablePointer<Int8>?
            if CMBlockBufferGetDataPointer(block, atOffset: 0, lengthAtOffsetOut: nil, totalLengthOut: &length, dataPointerOut: &ptr) == noErr,
               let rawPtr = ptr, length >= 4 {
                let count = min(length / 4, 2048)
                let floats = UnsafeRawPointer(rawPtr).bindMemory(to: Float.self, capacity: count)
                for i in stride(from: 0, to: count, by: 4) {
                    let v = abs(floats[i])
                    if v.isFinite && v > peak {
                        peak = v
                    }
                }
            }
        }

        lock.lock()
        if startTime == nil {
            startTime = pts
        }
        let relSec = max(0, Int(pts - (startTime ?? pts)))
        if isMic {
            liveMicPeak = max(liveMicPeak * 0.55, min(1.0, peak * 3.8))
        } else {
            liveSysPeak = max(liveSysPeak * 0.55, min(1.0, peak * 3.8))
        }
        if peak >= threshold {
            if isMic {
                micActiveSeconds.insert(relSec)
            } else {
                sysActiveSeconds.insert(relSec)
            }
        }
        lock.unlock()
    }

    func sampleLiveLevels() -> (Float, Float) {
        lock.lock()
        let mic = liveMicPeak
        let sys = liveSysPeak
        liveMicPeak *= 0.72
        liveSysPeak *= 0.72
        lock.unlock()
        return (mic, sys)
    }

    func writeTimeline(to url: URL) {
        lock.lock()
        let micSecs = micActiveSeconds.sorted()
        let sysSecs = sysActiveSeconds.sorted()
        lock.unlock()

        func buildRanges(_ secs: [Int]) -> [(Int, Int)] {
            guard !secs.isEmpty else { return [] }
            var ranges: [(Int, Int)] = []
            var start = secs[0]
            var prev = secs[0]
            for s in secs.dropFirst() {
                if s <= prev + 2 { // agrupa pausas curtas de até 2s de respiração
                    prev = s
                } else {
                    ranges.append((start, prev + 1))
                    start = s
                    prev = s
                }
            }
            ranges.append((start, prev + 1))
            return ranges
        }

        func fmt(_ s: Int) -> String {
            String(format: "%02d:%02d", s / 60, s % 60)
        }

        struct Event {
            let start: Int
            let end: Int
            let label: String
        }

        var events: [Event] = []
        for (s, e) in buildRanges(micSecs) {
            events.append(Event(start: s, end: e, label: "VOCÊ (Microfone Local)"))
        }
        for (s, e) in buildRanges(sysSecs) {
            events.append(Event(start: s, end: e, label: "PARTICIPANTE (Áudio da Call)"))
        }
        events.sort { $0.start == $1.start ? $0.label < $1.label : $0.start < $1.start }

        var lines = [
            "# Mapa de Atividade de Voz por Canal de Hardware",
            "# Use este mapa junto com call_completa.m4a para saber com 100% de certeza quando seu microfone falou vs quando a Call falou.",
            ""
        ]
        if events.isEmpty {
            lines.append("(Nenhuma fala acima do limiar detectada)")
        } else {
            for ev in events {
                lines.append("[\(fmt(ev.start)) - \(fmt(ev.end))] \(ev.label)")
            }
        }
        let content = lines.joined(separator: "\n") + "\n"
        try? content.write(to: url, atomically: true, encoding: .utf8)
    }
}

final class AudioFileWriter: @unchecked Sendable {
    let fileURL: URL
    private var assetWriter: AVAssetWriter?
    private var writerInput: AVAssetWriterInput?
    private let queue: DispatchQueue
    private var isStarted = false
    private var isFinished = false
    private(set) var sampleCount: Int = 0
    private var sessionStartTime: CMTime?

    init(fileURL: URL, queueLabel: String) {
        self.fileURL = fileURL
        self.queue = DispatchQueue(label: queueLabel, qos: .userInitiated)
        try? FileManager.default.removeItem(at: fileURL)
    }

    func setSessionStartTime(_ time: CMTime) {
        queue.sync {
            self.sessionStartTime = time
        }
    }

    func append(_ sampleBuffer: CMSampleBuffer) {
        queue.sync {
            guard !isFinished else { return }
            guard CMSampleBufferDataIsReady(sampleBuffer) else { return }
            guard let formatDesc = CMSampleBufferGetFormatDescription(sampleBuffer) else { return }

            if !isStarted {
                do {
                    let writer = try AVAssetWriter(outputURL: fileURL, fileType: .m4a)
                    var channels = 1
                    var sampleRate: Double = 48000
                    if let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(formatDesc)?.pointee {
                        if asbd.mChannelsPerFrame > 0 {
                            channels = min(Int(asbd.mChannelsPerFrame), 2)
                        }
                        if asbd.mSampleRate > 0 {
                            sampleRate = asbd.mSampleRate
                        }
                    }
                    // 48kHz preserva pronúncia limpa do inglês (th, s, ed) e 64kbps mantém o arquivo super leve
                    let audioSettings: [String: Any] = [
                        AVFormatIDKey: kAudioFormatMPEG4AAC,
                        AVSampleRateKey: sampleRate,
                        AVNumberOfChannelsKey: channels,
                        AVEncoderBitRateKey: 64000
                    ]
                    // sourceFormatHint: nil permite que o AVAssetWriter converta automaticamente caso o microfone/fone mude de taxa de amostragem ao entrar na call
                    let input = AVAssetWriterInput(mediaType: .audio, outputSettings: audioSettings, sourceFormatHint: nil)
                    input.expectsMediaDataInRealTime = true
                    if writer.canAdd(input) {
                        writer.add(input)
                    }
                    guard writer.startWriting() else {
                        return
                    }
                    let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
                    let startTime = sessionStartTime ?? pts
                    writer.startSession(atSourceTime: min(startTime, pts))
                    self.assetWriter = writer
                    self.writerInput = input
                    self.isStarted = true
                } catch {
                    fputs("Erro ao iniciar writer (\(fileURL.lastPathComponent)): \(error)\n", stderr)
                    return
                }
            }

            if let input = writerInput, input.isReadyForMoreMediaData {
                if input.append(sampleBuffer) {
                    sampleCount += 1
                }
            }
        }
    }

    func finish() async {
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            queue.async {
                guard self.isStarted, !self.isFinished, let writer = self.assetWriter else {
                    self.isFinished = true
                    continuation.resume()
                    return
                }
                self.isFinished = true
                self.writerInput?.markAsFinished()
                writer.finishWriting {
                    continuation.resume()
                }
            }
        }
    }
}

final class CallRecorderDelegate: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    let systemWriter: AudioFileWriter
    let micWriter: AudioFileWriter
    let tracker = VoiceTimelineTracker()

    init(systemFileURL: URL, micFileURL: URL) {
        self.systemWriter = AudioFileWriter(fileURL: systemFileURL, queueLabel: "com.antigravity.gravador.system")
        self.micWriter = AudioFileWriter(fileURL: micFileURL, queueLabel: "com.antigravity.gravador.mic")
        super.init()
    }

    func setStartTime(_ time: CMTime) {
        systemWriter.setSessionStartTime(time)
        micWriter.setSessionStartTime(time)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of outputType: SCStreamOutputType) {
        switch outputType {
        case .audio:
            tracker.inspect(sampleBuffer, isMic: false)
            systemWriter.append(sampleBuffer)
        case .microphone:
            tracker.inspect(sampleBuffer, isMic: true)
            micWriter.append(sampleBuffer)
        default:
            break
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fputs("Aviso: Stream parou: \(error.localizedDescription)\n", stderr)
    }
}

func mergeAndChunkAudioFiles(micURL: URL, systemURL: URL, sessionDir: URL) async throws -> URL {
    let outputURL = sessionDir.appendingPathComponent("call_completa.m4a")
    try? FileManager.default.removeItem(at: outputURL)
    let composition = AVMutableComposition()
    var tracksAdded = 0
    var maxDuration: CMTime = .zero

    let urls = [micURL, systemURL].filter { FileManager.default.fileExists(atPath: $0.path) }
    for url in urls {
        let asset = AVURLAsset(url: url)
        let assetTracks = try await asset.loadTracks(withMediaType: .audio)
        let duration = try await asset.load(.duration)
        if let assetTrack = assetTracks.first, duration.seconds > 0.05 {
            if let compTrack = composition.addMutableTrack(withMediaType: .audio, preferredTrackID: kCMPersistentTrackID_Invalid) {
                try compTrack.insertTimeRange(CMTimeRange(start: .zero, duration: duration), of: assetTrack, at: .zero)
                tracksAdded += 1
                if duration > maxDuration {
                    maxDuration = duration
                }
            }
        }
    }

    guard tracksAdded > 0 else {
        throw NSError(domain: "GravadorCall", code: 1, userInfo: [NSLocalizedDescriptionKey: "Nenhum áudio capturado no período."])
    }

    guard let exportSession = AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetAppleM4A) else {
        throw NSError(domain: "GravadorCall", code: 2, userInfo: [NSLocalizedDescriptionKey: "Falha ao criar sessão de exportação."])
    }

    try await exportSession.export(to: outputURL, as: .m4a)

    func compressToLeve(src: URL, dst: URL) {
        try? FileManager.default.removeItem(at: dst)
        let p = Process()
        p.executableURL = URL(fileURLWithPath: "/usr/bin/afconvert")
        p.arguments = ["-f", "m4af", "-d", "aac", "-b", "48000", "-c", "1", src.path, dst.path]
        try? p.run()
        p.waitUntilExit()
    }

    // Se a aula/reunião tiver mais de 20 minutos (1200s), divide automaticamente em partes de 20 min para transcrição 100% fiel sem pular trechos
    let chunkSeconds: Double = 1200
    if maxDuration.seconds > chunkSeconds + 60 {
        var partIndex = 1
        var cursor: Double = 0
        while cursor < maxDuration.seconds {
            let len = min(chunkSeconds, maxDuration.seconds - cursor)
            let partURL = sessionDir.appendingPathComponent(String(format: "parte_%02d.m4a", partIndex))
            let partLeveURL = sessionDir.appendingPathComponent(String(format: "parte_%02d_leve.m4a", partIndex))
            try? FileManager.default.removeItem(at: partURL)
            if let partExport = AVAssetExportSession(asset: composition, presetName: AVAssetExportPresetAppleM4A) {
                partExport.timeRange = CMTimeRange(
                    start: CMTime(seconds: cursor, preferredTimescale: 600),
                    duration: CMTime(seconds: len, preferredTimescale: 600)
                )
                try? await partExport.export(to: partURL, as: .m4a)
                compressToLeve(src: partURL, dst: partLeveURL)
                try? FileManager.default.removeItem(at: partURL)
            }
            cursor += len
            partIndex += 1
        }
    } else {
        let leveURL = sessionDir.appendingPathComponent("call_leve.m4a")
        compressToLeve(src: outputURL, dst: leveURL)
    }

    return outputURL
}

@main
struct GravadorCallApp {
    static let baseDir: URL = {
        if let envDir = ProcessInfo.processInfo.environment["GRAVADOR_DATA_DIR"], !envDir.isEmpty {
            return URL(fileURLWithPath: envDir)
        }
        let exeURL = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
        return exeURL.deletingLastPathComponent().appendingPathComponent("gravacoes")
    }()
    static var stopFileURL: URL { baseDir.appendingPathComponent(".stop") }
    static var pidFileURL: URL { baseDir.appendingPathComponent(".pid") }
    static var startedAtFileURL: URL { baseDir.appendingPathComponent(".started_at") }
    static var liveLevelsFileURL: URL { baseDir.appendingPathComponent(".live_levels.json") }
    static var latestFileURL: URL { baseDir.appendingPathComponent("ultima_gravacao.txt") }

    static func main() async {
        _ = NSApplication.shared.setActivationPolicy(.prohibited)
        let args = CommandLine.arguments
        let command = args.count > 1 ? args[1] : "status"

        try? FileManager.default.createDirectory(at: baseDir, withIntermediateDirectories: true)

        switch command {
        case "record":
            let durationSec: Double? = args.count > 2 ? Double(args[2]) : nil
            let customName: String? = args.count > 3 ? args[3] : nil
            await runRecording(durationSeconds: durationSec, customName: customName)

        case "stop":
            stopRecording()

        case "status":
            printStatus()

        default:
            print("Uso: gravador-call [record [segundos] [nome] | stop | status]")
        }
    }

    static func printStatus() {
        if FileManager.default.fileExists(atPath: pidFileURL.path),
           let pidStr = try? String(contentsOf: pidFileURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
           let pid = Int32(pidStr),
           kill(pid, 0) == 0 {
            print("STATUS: GRAVANDO (PID \(pid))")
        } else {
            print("STATUS: PARADO")
        }
        if let latest = try? String(contentsOf: latestFileURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines) {
            print("ULTIMA_GRAVACAO: \(latest)")
        }
    }

    static func stopRecording() {
        FileManager.default.createFile(atPath: stopFileURL.path, contents: Data("stop".utf8))
        if let pidStr = try? String(contentsOf: pidFileURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
           let pid = Int32(pidStr) {
            kill(pid, SIGINT)
        }
        for _ in 0..<150 {
            if !FileManager.default.fileExists(atPath: pidFileURL.path) {
                break
            }
            usleep(30_000)
        }
        if let latest = try? String(contentsOf: latestFileURL, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines) {
            print("GRAVACAO_FINALIZADA: \(latest)")
        }
    }

    static func runRecording(durationSeconds: Double?, customName: String?) async {
        try? FileManager.default.removeItem(at: stopFileURL)
        let myPid = ProcessInfo.processInfo.processIdentifier
        try? "\(myPid)".write(to: pidFileURL, atomically: true, encoding: .utf8)
        try? "\(Date().timeIntervalSince1970)".write(to: startedAtFileURL, atomically: true, encoding: .utf8)

        defer {
            try? FileManager.default.removeItem(at: pidFileURL)
            try? FileManager.default.removeItem(at: startedAtFileURL)
            try? FileManager.default.removeItem(at: stopFileURL)
            try? "{\"recording\":false,\"mic\":0,\"sys\":0,\"elapsed\":0}".write(to: liveLevelsFileURL, atomically: true, encoding: .utf8)
        }

        let formatter = DateFormatter()
        formatter.dateFormat = "yyyy-MM-dd_HH-mm-ss"
        let timestamp = formatter.string(from: Date())
        let folderName = customName != nil ? "\(timestamp)_\(customName!)" : "call_\(timestamp)"
        let sessionDir = baseDir.appendingPathComponent(folderName)
        try? FileManager.default.createDirectory(at: sessionDir, withIntermediateDirectories: true)
        try? sessionDir.path.write(to: latestFileURL, atomically: true, encoding: .utf8)

        let micURL = sessionDir.appendingPathComponent("apenas_voce.m4a")
        let systemURL = sessionDir.appendingPathComponent("apenas_participantes.m4a")
        let timelineURL = sessionDir.appendingPathComponent("mapa_quem_falou.txt")

        let delegate = CallRecorderDelegate(systemFileURL: systemURL, micFileURL: micURL)
        let startTime = CMClockGetTime(CMClockGetHostTimeClock())
        delegate.setStartTime(startTime)

        var stream: SCStream?
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
            guard let display = content.displays.first else {
                fputs("ERRO: Nenhum display encontrado.\n", stderr)
                return
            }
            let filter = SCContentFilter(display: display, excludingWindows: [])
            let config = SCStreamConfiguration()
            config.capturesAudio = true
            config.excludesCurrentProcessAudio = true
            config.sampleRate = 48000
            config.channelCount = 1
            config.captureMicrophone = true
            if let defaultMic = AVCaptureDevice.default(for: .audio) {
                config.microphoneCaptureDeviceID = defaultMic.uniqueID
            }
            config.width = 2
            config.height = 2
            config.minimumFrameInterval = CMTime(value: 1, timescale: 1)

            let scStream = SCStream(filter: filter, configuration: config, delegate: delegate)
            let sysQueue = DispatchQueue(label: "com.antigravity.gravador.sysCapture", qos: .userInitiated)
            let micQueue = DispatchQueue(label: "com.antigravity.gravador.micCapture", qos: .userInitiated)
            try scStream.addStreamOutput(delegate, type: .audio, sampleHandlerQueue: sysQueue)
            try scStream.addStreamOutput(delegate, type: .microphone, sampleHandlerQueue: micQueue)
            try await scStream.startCapture()
            stream = scStream
        } catch {
            fputs("ERRO ao iniciar captura: \(error.localizedDescription)\n", stderr)
            return
        }

        print("GRAVACAO_INICIADA: \(sessionDir.path)")
        fflush(stdout)

        signal(SIGINT, SIG_IGN)
        signal(SIGTERM, SIG_IGN)
        let sigIntSource = DispatchSource.makeSignalSource(signal: SIGINT, queue: .main)
        let sigTermSource = DispatchSource.makeSignalSource(signal: SIGTERM, queue: .main)
        sigIntSource.setEventHandler {
            FileManager.default.createFile(atPath: stopFileURL.path, contents: nil)
        }
        sigTermSource.setEventHandler {
            FileManager.default.createFile(atPath: stopFileURL.path, contents: nil)
        }
        sigIntSource.resume()
        sigTermSource.resume()

        let startDate = Date()
        var tickCounter = 0
        while !FileManager.default.fileExists(atPath: stopFileURL.path) {
            let elapsed = Date().timeIntervalSince(startDate)
            if let maxSec = durationSeconds, elapsed >= maxSec {
                break
            }
            tickCounter += 1
            if tickCounter % 2 == 0 {
                let (micLvl, sysLvl) = delegate.tracker.sampleLiveLevels()
                let json = String(
                    format: "{\"recording\":true,\"session\":\"%@\",\"elapsed\":%.1f,\"mic\":%.3f,\"sys\":%.3f}",
                    folderName, elapsed, micLvl, sysLvl
                )
                try? json.write(to: liveLevelsFileURL, atomically: true, encoding: .utf8)
            }
            try? await Task.sleep(nanoseconds: 40_000_000)
        }

        if let scStream = stream {
            try? await scStream.stopCapture()
        }

        await delegate.micWriter.finish()
        await delegate.systemWriter.finish()
        delegate.tracker.writeTimeline(to: timelineURL)

        _ = try? await mergeAndChunkAudioFiles(micURL: micURL, systemURL: systemURL, sessionDir: sessionDir)
        print("PASTA_PRONTA: \(sessionDir.path) (Mic: \(delegate.micWriter.sampleCount) | Call: \(delegate.systemWriter.sampleCount))")
    }
}
