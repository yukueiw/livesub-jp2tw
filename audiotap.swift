// audiotap — streams whatever your Mac is playing to stdout as raw audio.
// First line is a text header: "RATE <hz> CH <channels>\n", then Float32 samples.
// Uses ScreenCaptureKit (needs Screen & System Audio Recording permission).

import Foundation
import ScreenCaptureKit
import CoreMedia

func err(_ s: String) { FileHandle.standardError.write((s + "\n").data(using: .utf8)!) }

final class AudioOut: NSObject, SCStreamOutput, SCStreamDelegate {
    let out = FileHandle.standardOutput
    var sentHeader = false
    var channels = 1

    func stream(_ stream: SCStream, didOutputSampleBuffer sb: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .audio, sb.isValid else { return }

        if !sentHeader {
            guard let fd = sb.formatDescription,
                  let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(fd)?.pointee else { return }
            let nonInterleaved = (asbd.mFormatFlags & kAudioFormatFlagIsNonInterleaved) != 0
            // Non-interleaved: we only write the first buffer (one channel).
            channels = nonInterleaved ? 1 : Int(asbd.mChannelsPerFrame)
            out.write("RATE \(Int(asbd.mSampleRate)) CH \(channels)\n".data(using: .utf8)!)
            sentHeader = true
        }

        try? sb.withAudioBufferList { abl, _ in
            guard let buf = abl.first, let data = buf.mData else { return }
            out.write(Data(bytes: data, count: Int(buf.mDataByteSize)))
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        err("audiotap stopped: \(error.localizedDescription)")
        exit(2)
    }
}

let output = AudioOut()

let content: SCShareableContent
do {
    content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
} catch {
    err("NEED_PERMISSION \(error.localizedDescription)")
    exit(1)
}
guard let display = content.displays.first else { err("No display found"); exit(1) }

let filter = SCContentFilter(display: display, excludingWindows: [])
let cfg = SCStreamConfiguration()
cfg.capturesAudio = true
cfg.excludesCurrentProcessAudio = true
cfg.sampleRate = 16000
cfg.channelCount = 1
// We only want audio; keep the video part as tiny and slow as possible.
cfg.width = 2
cfg.height = 2
cfg.minimumFrameInterval = CMTime(value: 1, timescale: 1)

let stream = SCStream(filter: filter, configuration: cfg, delegate: output)
do {
    try stream.addStreamOutput(output, type: .audio, sampleHandlerQueue: DispatchQueue(label: "audio"))
    try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: DispatchQueue(label: "screen"))
    try await stream.startCapture()
} catch {
    err("NEED_PERMISSION \(error.localizedDescription)")
    exit(1)
}
err("READY")

while true { try await Task.sleep(nanoseconds: 3_600_000_000_000) }
