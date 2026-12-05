import Foundation
import AppKit
import AVFoundation
import ScreenCaptureKit
import CoreAudio
import CoreMedia
import CoreGraphics
import QuartzCore

// MARK: - CoreAudio Hardware Helpers & Route Watcher

func isAnyHardwareOutputRunning() -> Bool {
    var propSize: UInt32 = 0
    var devsAddr = AudioObjectPropertyAddress(
        mSelector: kAudioHardwarePropertyDevices,
        mScope: kAudioObjectPropertyScopeGlobal,
        mElement: kAudioObjectPropertyElementMain
    )
    guard AudioObjectGetPropertyDataSize(AudioObjectID(kAudioObjectSystemObject), &devsAddr, 0, nil, &propSize) == noErr,
          propSize >= UInt32(MemoryLayout<AudioDeviceID>.size) else {
        return false
    }
    let count = Int(propSize) / MemoryLayout<AudioDeviceID>.size
    var deviceIDs = [AudioDeviceID](repeating: 0, count: count)
    guard AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &devsAddr, 0, nil, &propSize, &deviceIDs) == noErr else {
        return false
    }

    for devID in deviceIDs {
        // Verifica se o dispositivo possui canais de saída
        var outCfgSize: UInt32 = 0
        var outCfgAddr = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyStreamConfiguration,
            mScope: kAudioObjectPropertyScopeOutput,
            mElement: kAudioObjectPropertyElementMain
        )
        guard AudioObjectGetPropertyDataSize(devID, &outCfgAddr, 0, nil, &outCfgSize) == noErr,
              outCfgSize >= UInt32(MemoryLayout<AudioBufferList>.size) else {
            continue
        }
        let rawPtr = UnsafeMutableRawPointer.allocate(byteCount: Int(outCfgSize), alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { rawPtr.deallocate() }
        guard AudioObjectGetPropertyData(devID, &outCfgAddr, 0, nil, &outCfgSize, rawPtr) == noErr else {
            continue
        }
        let abl = UnsafeMutableAudioBufferListPointer(rawPtr.assumingMemoryBound(to: AudioBufferList.self))
        var outChannels: UInt32 = 0
        for buf in abl {
            outChannels += buf.mNumberChannels
        }
        guard outChannels > 0 else { continue }

        var running: UInt32 = 0
        var runSize = UInt32(MemoryLayout<UInt32>.size)
        var runAddr = AudioObjectPropertyAddress(
            mSelector: kAudioDevicePropertyDeviceIsRunningSomewhere,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        if AudioObjectGetPropertyData(devID, &runAddr, 0, nil, &runSize, &running) == noErr, running != 0 {
            return true
        }
    }
    return false
}

final class AudioRouteMonitor: @unchecked Sendable {
    private let queue = DispatchQueue(label: "com.antigravity.gravador.routeMonitor", qos: .utility)
    private var inputListener: AudioObjectPropertyListenerBlock?
    private var outputListener: AudioObjectPropertyListenerBlock?
    private var sysOutputListener: AudioObjectPropertyListenerBlock?
    private var devicesListener: AudioObjectPropertyListenerBlock?
    var onInputRouteChanged: (@Sendable () -> Void)?
    var onOutputRouteChanged: (@Sendable () -> Void)?

    func start() {
        let sysObj = AudioObjectID(kAudioObjectSystemObject)

        let inBlock: AudioObjectPropertyListenerBlock = { [weak self] _, _ in
            self?.onInputRouteChanged?()
        }
        let outBlock: AudioObjectPropertyListenerBlock = { [weak self] _, _ in
            self?.onOutputRouteChanged?()
        }
        let devBlock: AudioObjectPropertyListenerBlock = { [weak self] _, _ in
            self?.onInputRouteChanged?()
            self?.onOutputRouteChanged?()
        }

        self.inputListener = inBlock
        self.outputListener = outBlock
        self.sysOutputListener = outBlock
        self.devicesListener = devBlock

        var inAddr = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDefaultInputDevice,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var outAddr = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDefaultOutputDevice,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var sysOutAddr = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDefaultSystemOutputDevice,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        var devsAddr = AudioObjectPropertyAddress(
            mSelector: kAudioHardwarePropertyDevices,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )

        AudioObjectAddPropertyListenerBlock(sysObj, &inAddr, queue, inBlock)
        AudioObjectAddPropertyListenerBlock(sysObj, &outAddr, queue, outBlock)
        AudioObjectAddPropertyListenerBlock(sysObj, &sysOutAddr, queue, outBlock)
        AudioObjectAddPropertyListenerBlock(sysObj, &devsAddr, queue, devBlock)
    }

    func stop() {
        let sysObj = AudioObjectID(kAudioObjectSystemObject)
        if let b = inputListener {
            var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultInputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            AudioObjectRemovePropertyListenerBlock(sysObj, &a, queue, b)
        }
        if let b = outputListener {
            var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            AudioObjectRemovePropertyListenerBlock(sysObj, &a, queue, b)
        }
        if let b = sysOutputListener {
            var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultSystemOutputDevice, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            AudioObjectRemovePropertyListenerBlock(sysObj, &a, queue, b)
        }
        if let b = devicesListener {
            var a = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDevices, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
            AudioObjectRemovePropertyListenerBlock(sysObj, &a, queue, b)
        }
        inputListener = nil
        outputListener = nil
        sysOutputListener = nil
        devicesListener = nil
    }
}

// MARK: - Voice Timeline & Stream Health Tracker

final class VoiceTimelineTracker: @unchecked Sendable {
    private let lock = NSLock()
    private var startTime: Double?
    private var micActiveSeconds = Set<Int>()
    private var sysActiveSeconds = Set<Int>()
    private var liveMicPeak: Float = 0
    private var liveSysPeak: Float = 0
    private var lastMicBufferHostTime: Double = CACurrentMediaTime()
    private var lastSysBufferHostTime: Double = CACurrentMediaTime()
    private var lastSysNonZeroHostTime: Double = CACurrentMediaTime()
    let threshold: Float

    init(threshold: Float = 0.015) {
        self.threshold = threshold
    }

    func setStartTime(_ seconds: Double) {
        lock.lock()
        self.startTime = seconds
        let now = CACurrentMediaTime()
        self.lastMicBufferHostTime = now
        self.lastSysBufferHostTime = now
        self.lastSysNonZeroHostTime = now
        lock.unlock()
    }

    func resetSysTimers() {
        lock.lock()
        let now = CACurrentMediaTime()
        self.lastSysBufferHostTime = now
        self.lastSysNonZeroHostTime = now
        lock.unlock()
    }

    func resetMicTimer() {
        lock.lock()
        self.lastMicBufferHostTime = CACurrentMediaTime()
        lock.unlock()
    }

    func healthSnapshot() -> (micIdleSec: Double, sysIdleSec: Double, sysZeroSec: Double) {
        lock.lock()
        let now = CACurrentMediaTime()
        let micIdle = now - lastMicBufferHostTime
        let sysIdle = now - lastSysBufferHostTime
        let sysZero = now - lastSysNonZeroHostTime
        lock.unlock()
        return (micIdle, sysIdle, sysZero)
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
                let totalFloats = length / 4
                let step = max(1, totalFloats / 512)
                let floats = UnsafeRawPointer(rawPtr).bindMemory(to: Float.self, capacity: totalFloats)
                var i = 0
                while i < totalFloats {
                    let v = abs(floats[i])
                    if v.isFinite && v > peak {
                        peak = v
                    }
                    i += step
                }
            }
        }

        let now = CACurrentMediaTime()
        lock.lock()
        if startTime == nil {
            startTime = pts
        }
        let relSec = max(0, Int(pts - (startTime ?? pts)))
        if isMic {
            lastMicBufferHostTime = now
            liveMicPeak = max(liveMicPeak * 0.55, min(1.0, peak * 3.8))
        } else {
            lastSysBufferHostTime = now
            if peak > 1e-7 {
                lastSysNonZeroHostTime = now
            }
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
                if s <= prev + 2 {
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

// MARK: - Gap-Free Sample-Accurate Audio File Writer (48kHz Mono AAC)

final class AudioFileWriter: @unchecked Sendable {
    let fileURL: URL
    private var assetWriter: AVAssetWriter?
    private var writerInput: AVAssetWriterInput?
    private let queue: DispatchQueue
    private var isStarted = false
    private var isFinished = false
    private(set) var sampleCount: Int = 0
    private var sessionStartTime: CMTime?
    private var nextExpectedPTS: CMTime?
    private var silenceFormatDesc: CMAudioFormatDescription?
    private let targetSampleRate: Double = 48000.0

    init(fileURL: URL, queueLabel: String) {
        self.fileURL = fileURL
        self.queue = DispatchQueue(label: queueLabel, qos: .userInitiated)
        try? FileManager.default.removeItem(at: fileURL)

        var asbd = AudioStreamBasicDescription(
            mSampleRate: targetSampleRate,
            mFormatID: kAudioFormatLinearPCM,
            mFormatFlags: kAudioFormatFlagIsFloat | kAudioFormatFlagIsPacked,
            mBytesPerPacket: 4,
            mFramesPerPacket: 1,
            mBytesPerFrame: 4,
            mChannelsPerFrame: 1,
            mBitsPerChannel: 32,
            mReserved: 0
        )
        var desc: CMAudioFormatDescription?
        if CMAudioFormatDescriptionCreate(
            allocator: kCFAllocatorDefault,
            asbd: &asbd,
            layoutSize: 0,
            layout: nil,
            magicCookieSize: 0,
            magicCookie: nil,
            extensions: nil,
            formatDescriptionOut: &desc
        ) == noErr {
            self.silenceFormatDesc = desc
        }
    }

    func setSessionStartTime(_ time: CMTime) {
        queue.sync {
            self.sessionStartTime = time
        }
    }

    private func ensureWriterStartedLocked(initialPTS: CMTime) -> Bool {
        if isStarted { return true }
        do {
            let writer = try AVAssetWriter(outputURL: fileURL, fileType: .m4a)
            let audioSettings: [String: Any] = [
                AVFormatIDKey: kAudioFormatMPEG4AAC,
                AVSampleRateKey: targetSampleRate,
                AVNumberOfChannelsKey: 1,
                AVEncoderBitRateKey: 64000
            ]
            let input = AVAssetWriterInput(mediaType: .audio, outputSettings: audioSettings, sourceFormatHint: nil)
            input.expectsMediaDataInRealTime = true
            if writer.canAdd(input) {
                writer.add(input)
            }
            guard writer.startWriting() else {
                return false
            }
            let baseStart = sessionStartTime ?? initialPTS
            let anchor = min(baseStart, initialPTS)
            writer.startSession(atSourceTime: anchor)
            self.assetWriter = writer
            self.writerInput = input
            self.nextExpectedPTS = anchor
            self.isStarted = true
            return true
        } catch {
            fputs("Erro ao iniciar writer (\(fileURL.lastPathComponent)): \(error)\n", stderr)
            return false
        }
    }

    /// Preenche qualquer lacuna temporal (> 45ms) com silêncio PCM exato (48kHz mono Float32)
    /// para manter sincronização absoluta entre microfone e áudio da call mesmo ao trocar fone/reiniciar stream.
    private func fillSilenceLocked(upTo targetPTS: CMTime) {
        guard let input = writerInput,
              let fmt = silenceFormatDesc,
              let currentPTS = nextExpectedPTS else { return }
        let gapSec = (targetPTS - currentPTS).seconds
        guard gapSec.isFinite, gapSec > 0.045 else { return }

        let sr = Int(targetSampleRate)
        var totalFramesRemaining = min(Int(gapSec * targetSampleRate), sr * 7200) // limite de segurança 2h
        var cursorPTS = currentPTS
        let maxChunkFrames = sr / 2 // blocos de 0.5s (24000 frames)

        while totalFramesRemaining > 0 && input.isReadyForMoreMediaData {
            let frames = min(totalFramesRemaining, maxChunkFrames)
            let byteLen = frames * 4
            var blockBuf: CMBlockBuffer?
            guard CMBlockBufferCreateWithMemoryBlock(
                allocator: kCFAllocatorDefault,
                memoryBlock: nil,
                blockLength: byteLen,
                blockAllocator: kCFAllocatorDefault,
                customBlockSource: nil,
                offsetToData: 0,
                dataLength: byteLen,
                flags: kCMBlockBufferAssureMemoryNowFlag,
                blockBufferOut: &blockBuf
            ) == noErr, let bbuf = blockBuf else { break }

            CMBlockBufferFillDataBytes(with: 0, blockBuffer: bbuf, offsetIntoDestination: 0, dataLength: byteLen)

            var sbuf: CMSampleBuffer?
            let pts48k = CMTimeConvertScale(cursorPTS, timescale: Int32(sr), method: .roundHalfAwayFromZero)
            guard CMAudioSampleBufferCreateReadyWithPacketDescriptions(
                allocator: kCFAllocatorDefault,
                dataBuffer: bbuf,
                formatDescription: fmt,
                sampleCount: frames,
                presentationTimeStamp: pts48k,
                packetDescriptions: nil,
                sampleBufferOut: &sbuf
            ) == noErr, let readyBuf = sbuf else { break }

            if !input.append(readyBuf) {
                break
            }
            let dur = CMTime(value: CMTimeValue(frames), timescale: Int32(sr))
            cursorPTS = pts48k + dur
            totalFramesRemaining -= frames
        }
        self.nextExpectedPTS = cursorPTS
    }

    func append(_ sampleBuffer: CMSampleBuffer) {
        queue.sync {
            guard !isFinished else { return }
            guard CMSampleBufferDataIsReady(sampleBuffer) else { return }
            let pts = CMSampleBufferGetPresentationTimeStamp(sampleBuffer)
            guard pts.isValid && !pts.isIndefinite && pts.seconds.isFinite else { return }

            guard ensureWriterStartedLocked(initialPTS: pts) else { return }
            guard let input = writerInput else { return }

            // Evita timestamps regressivos/sobrepostos durante reconexão rápida de dispositivo
            if let expected = nextExpectedPTS {
                let delta = (pts - expected).seconds
                if delta < -0.005 {
                    return
                }
                if delta > 0.045 {
                    fillSilenceLocked(upTo: pts)
                }
            }

            if input.isReadyForMoreMediaData {
                if input.append(sampleBuffer) {
                    sampleCount += 1
                    let dur = CMSampleBufferGetDuration(sampleBuffer)
                    if dur.isValid && !dur.isIndefinite && dur.seconds > 0 {
                        nextExpectedPTS = pts + dur
                    } else {
                        let numSamples = CMSampleBufferGetNumSamples(sampleBuffer)
                        if numSamples > 0 {
                            nextExpectedPTS = pts + CMTime(value: CMTimeValue(numSamples), timescale: Int32(targetSampleRate))
                        } else {
                            nextExpectedPTS = pts
                        }
                    }
                }
            }
        }
    }

    func finish(endTime: CMTime? = nil) async {
        await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
            queue.async {
                guard !self.isFinished else {
                    continuation.resume()
                    return
                }
                if let endPTS = endTime, endPTS.isValid, !endPTS.isIndefinite {
                    if !self.isStarted {
                        _ = self.ensureWriterStartedLocked(initialPTS: self.sessionStartTime ?? endPTS)
                    }
                    if self.isStarted {
                        self.fillSilenceLocked(upTo: endPTS)
                    }
                }
                guard self.isStarted, let writer = self.assetWriter else {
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

// MARK: - Self-Healing Microphone Capture (Independent from ScreenCaptureKit!)

final class SelfHealingMicRecorder: NSObject, AVCaptureAudioDataOutputSampleBufferDelegate, @unchecked Sendable {
    private let micWriter: AudioFileWriter
    private let tracker: VoiceTimelineTracker
    private let controlQueue = DispatchQueue(label: "com.antigravity.gravador.micControl", qos: .userInitiated)
    private let sampleQueue = DispatchQueue(label: "com.antigravity.gravador.micSample", qos: .userInitiated)
    private var captureSession: AVCaptureSession?
    private(set) var currentDeviceUID: String?
    private var isStopped = false
    private var observers: [NSObjectProtocol] = []

    init(micWriter: AudioFileWriter, tracker: VoiceTimelineTracker) {
        self.micWriter = micWriter
        self.tracker = tracker
        super.init()
    }

    func start() {
        controlQueue.sync {
            isStopped = false
            rebuildSessionLocked(force: true)
        }
        let nc = NotificationCenter.default
        let c1 = nc.addObserver(forName: AVCaptureDevice.wasConnectedNotification, object: nil, queue: nil) { [weak self] _ in
            self?.scheduleRebind(delaySec: 0.4)
        }
        let c2 = nc.addObserver(forName: AVCaptureDevice.wasDisconnectedNotification, object: nil, queue: nil) { [weak self] _ in
            self?.scheduleRebind(delaySec: 0.4)
        }
        observers = [c1, c2]
    }

    func scheduleRebind(delaySec: Double = 0.35, force: Bool = false) {
        controlQueue.asyncAfter(deadline: .now() + delaySec) { [weak self] in
            guard let self = self, !self.isStopped else { return }
            self.rebuildSessionLocked(force: force)
        }
    }

    private func rebuildSessionLocked(force: Bool) {
        guard !isStopped else { return }
        let defaultMic = AVCaptureDevice.default(for: .audio) ?? AVCaptureDevice.DiscoverySession(
            deviceTypes: [.microphone, .external],
            mediaType: .audio,
            position: .unspecified
        ).devices.first

        guard let mic = defaultMic else {
            return
        }

        if !force,
           let session = captureSession,
           session.isRunning,
           currentDeviceUID == mic.uniqueID {
            return
        }

        if let old = captureSession {
            if old.isRunning {
                old.stopRunning()
            }
            captureSession = nil
        }

        let session = AVCaptureSession()
        do {
            let input = try AVCaptureDeviceInput(device: mic)
            session.beginConfiguration()
            if session.canAddInput(input) {
                session.addInput(input)
            }
            let output = AVCaptureAudioDataOutput()
            // Normaliza qualquer microfone (interno, P2 ou AirPods Bluetooth) para 48kHz Mono Float32
            output.audioSettings = [
                AVFormatIDKey: kAudioFormatLinearPCM,
                AVSampleRateKey: 48000.0,
                AVNumberOfChannelsKey: 1,
                AVLinearPCMBitDepthKey: 32,
                AVLinearPCMIsFloatKey: true,
                AVLinearPCMIsBigEndianKey: false,
                AVLinearPCMIsNonInterleaved: false
            ]
            output.setSampleBufferDelegate(self, queue: sampleQueue)
            if session.canAddOutput(output) {
                session.addOutput(output)
            }
            session.commitConfiguration()
            session.startRunning()
            self.captureSession = session
            self.currentDeviceUID = mic.uniqueID
            self.tracker.resetMicTimer()
        } catch {
            fputs("Aviso: Falha ao vincular microfone (\(mic.localizedName)): \(error.localizedDescription)\n", stderr)
        }
    }

    func stop() {
        for obs in observers {
            NotificationCenter.default.removeObserver(obs)
        }
        observers.removeAll()
        controlQueue.sync {
            isStopped = true
            if let s = captureSession, s.isRunning {
                s.stopRunning()
            }
            captureSession = nil
        }
    }

    func captureOutput(_ output: AVCaptureOutput, didOutput sampleBuffer: CMSampleBuffer, from connection: AVCaptureConnection) {
        tracker.inspect(sampleBuffer, isMic: true)
        micWriter.append(sampleBuffer)
    }
}

// MARK: - Self-Healing System Audio Capture (ScreenCaptureKit + Overload Recovery)

final class CallRecorderDelegate: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    let systemWriter: AudioFileWriter
    let micWriter: AudioFileWriter
    let tracker = VoiceTimelineTracker()
    private let stateLock = NSLock()
    private var _streamStoppedError = false

    var didStreamStop: Bool {
        get {
            stateLock.lock()
            defer { stateLock.unlock() }
            return _streamStoppedError
        }
        set {
            stateLock.lock()
            _streamStoppedError = newValue
            stateLock.unlock()
        }
    }

    init(systemFileURL: URL, micFileURL: URL) {
        self.systemWriter = AudioFileWriter(fileURL: systemFileURL, queueLabel: "com.antigravity.gravador.system")
        self.micWriter = AudioFileWriter(fileURL: micFileURL, queueLabel: "com.antigravity.gravador.mic")
        super.init()
    }

    func setStartTime(_ time: CMTime) {
        systemWriter.setSessionStartTime(time)
        micWriter.setSessionStartTime(time)
        tracker.setStartTime(time.seconds)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sampleBuffer: CMSampleBuffer, of outputType: SCStreamOutputType) {
        switch outputType {
        case .audio:
            tracker.inspect(sampleBuffer, isMic: false)
            systemWriter.append(sampleBuffer)
        case .screen:
            // Consumidor leve obrigatório para eliminar os erros de XPC "Dropping frame" no replayd!
            break
        default:
            break
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        fputs("Aviso: SCStream interrompido (\(error.localizedDescription)). Agendando reconexão automática...\n", stderr)
        didStreamStop = true
    }
}

func startSystemAudioStream(
    delegate: CallRecorderDelegate,
    sysQueue: DispatchQueue,
    screenQueue: DispatchQueue,
    displayIndexHint: Int = 0
) async throws -> SCStream {
    let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: false)
    guard !content.displays.isEmpty else {
        throw NSError(domain: "GravadorCall", code: 10, userInfo: [NSLocalizedDescriptionKey: "Nenhum display encontrado."])
    }
    let idx = max(0, displayIndexHint) % content.displays.count
    let display = content.displays[idx]
    let filter = SCContentFilter(display: display, excludingWindows: [])

    let config = SCStreamConfiguration()
    config.capturesAudio = true
    config.excludesCurrentProcessAudio = false
    config.sampleRate = 48000
    config.channelCount = 1
    // Microfone roda isolado via SelfHealingMicRecorder (alivia o replayd e nunca cai ao mexer no fone!)
    config.captureMicrophone = false
    config.width = 2
    config.height = 2
    config.minimumFrameInterval = CMTime(value: 10, timescale: 1) // 0.1 fps (1 quadro minúsculo a cada 10s)
    config.queueDepth = 1
    config.showsCursor = false

    delegate.didStreamStop = false
    delegate.tracker.resetSysTimers()

    let scStream = SCStream(filter: filter, configuration: config, delegate: delegate)
    try scStream.addStreamOutput(delegate, type: .screen, sampleHandlerQueue: screenQueue)
    try scStream.addStreamOutput(delegate, type: .audio, sampleHandlerQueue: sysQueue)
    try await scStream.startCapture()
    return scStream
}

// MARK: - Final Mix & Chunking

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

// MARK: - CLI Entrypoint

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
        for _ in 0..<200 {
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

        // 1. Inicia captura independente e auto-recuperável de microfone
        let micRecorder = SelfHealingMicRecorder(micWriter: delegate.micWriter, tracker: delegate.tracker)
        micRecorder.start()

        // 2. Inicia captura de áudio do sistema via ScreenCaptureKit
        let sysQueue = DispatchQueue(label: "com.antigravity.gravador.sysCapture", qos: .userInitiated)
        let screenQueue = DispatchQueue(label: "com.antigravity.gravador.screenSink", qos: .background)
        var displayRotation = 0
        var stream: SCStream?

        do {
            stream = try await startSystemAudioStream(
                delegate: delegate,
                sysQueue: sysQueue,
                screenQueue: screenQueue,
                displayIndexHint: displayRotation
            )
        } catch {
            micRecorder.stop()
            fputs("ERRO ao iniciar captura do sistema: \(error.localizedDescription)\n", stderr)
            return
        }

        // 3. Monitora alterações de rota de hardware (plug/unplug fone P2, AirPods, HDMI)
        final class RouteFlagBox: @unchecked Sendable {
            private let lock = NSLock()
            private var pendingSysChangeTime: Double = 0
            func markOutputChanged() {
                lock.lock()
                pendingSysChangeTime = CACurrentMediaTime()
                lock.unlock()
            }
            func consumeOutputChangeIfSettled(debounceSec: Double = 0.55) -> Bool {
                lock.lock()
                defer { lock.unlock() }
                guard pendingSysChangeTime > 0 else { return false }
                if CACurrentMediaTime() - pendingSysChangeTime >= debounceSec {
                    pendingSysChangeTime = 0
                    return true
                }
                return false
            }
        }
        let routeBox = RouteFlagBox()
        let routeMonitor = AudioRouteMonitor()
        routeMonitor.onInputRouteChanged = { [weak micRecorder] in
            micRecorder?.scheduleRebind(delaySec: 0.4)
        }
        routeMonitor.onOutputRouteChanged = {
            routeBox.markOutputChanged()
        }
        routeMonitor.start()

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
        var lastWatchdogCheck = CACurrentMediaTime()
        var lastStreamRestart = CACurrentMediaTime()
        var consecutiveSilentRestarts = 0
        let backoffSteps: [Double] = [3.5, 10.0, 25.0, 60.0]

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

            // Watchdog de auto-recuperação (~1x por segundo)
            let now = CACurrentMediaTime()
            if now - lastWatchdogCheck >= 1.0 {
                lastWatchdogCheck = now
                let health = delegate.tracker.healthSnapshot()

                // Se chegou áudio real (não-zero), zera backoff de silêncio
                if health.sysZeroSec < 1.5 {
                    consecutiveSilentRestarts = 0
                }

                // A) Verifica saúde do microfone (caso mude de ID ou pare de enviar buffers)
                if health.micIdleSec > 2.5 {
                    micRecorder.scheduleRebind(delaySec: 0.05, force: true)
                } else if let curDefault = AVCaptureDevice.default(for: .audio)?.uniqueID,
                          curDefault != micRecorder.currentDeviceUID {
                    micRecorder.scheduleRebind(delaySec: 0.1, force: false)
                }

                // B) Verifica saúde do áudio da call (SCStream / replayd)
                let routeChanged = routeBox.consumeOutputChangeIfSettled()
                let streamDied = delegate.didStreamStop || health.sysIdleSec > 3.0
                let silentThreshold = backoffSteps[min(consecutiveSilentRestarts, backoffSteps.count - 1)]
                let tapSilencedDuringActiveAudio = (health.sysZeroSec >= silentThreshold) && isAnyHardwareOutputRunning()

                if (routeChanged || streamDied || tapSilencedDuringActiveAudio) && (now - lastStreamRestart >= 2.0) {
                    lastStreamRestart = now
                    if tapSilencedDuringActiveAudio && !routeChanged && !streamDied {
                        consecutiveSilentRestarts += 1
                        displayRotation += 1
                    } else {
                        consecutiveSilentRestarts = 0
                    }

                    if let oldStream = stream {
                        try? await oldStream.stopCapture()
                        stream = nil
                    }
                    do {
                        stream = try await startSystemAudioStream(
                            delegate: delegate,
                            sysQueue: sysQueue,
                            screenQueue: screenQueue,
                            displayIndexHint: displayRotation
                        )
                    } catch {
                        fputs("Aviso: Tentativa de reconexão do SCStream falhou: \(error.localizedDescription)\n", stderr)
                    }
                }
            }

            try? await Task.sleep(nanoseconds: 40_000_000)
        }

        routeMonitor.stop()
        micRecorder.stop()

        if let scStream = stream {
            try? await scStream.stopCapture()
        }

        let endTime = CMClockGetTime(CMClockGetHostTimeClock())
        await delegate.micWriter.finish(endTime: endTime)
        await delegate.systemWriter.finish(endTime: endTime)
        delegate.tracker.writeTimeline(to: timelineURL)

        _ = try? await mergeAndChunkAudioFiles(micURL: micURL, systemURL: systemURL, sessionDir: sessionDir)
        print("PASTA_PRONTA: \(sessionDir.path) (Mic: \(delegate.micWriter.sampleCount) | Call: \(delegate.systemWriter.sampleCount))")
    }
}
