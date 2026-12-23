// build.sh joins this file to ChibiEngine.swift and the front end. It never opens an audio device.
private let inputLimit = 512
private let rate: UInt32 = 24_000
private let maxFrames = 24_000 * 20

@main private struct ChibiSpeak {
    static func fail(_ code: Int32, _ fixedReason: String) -> Never {
        try? FileHandle.standardError.write(contentsOf: Data((fixedReason + "\n").utf8))
        exit(code)
    }

    static func input() -> String {
        var data = Data()
        do {
            while data.count <= inputLimit {
                let remainder = inputLimit + 1 - data.count
                guard let chunk = try FileHandle.standardInput.read(upToCount: remainder), !chunk.isEmpty else { break }
                data.append(chunk)
            }
        } catch { fail(65, "invalid_input") }
        guard data.count <= inputLimit else { fail(65, "input_too_large") }
        if data.last == 10 {
            data.removeLast()
            if data.last == 13 { data.removeLast() }
        }
        guard let raw = String(data: data, encoding: .utf8),
              !raw.unicodeScalars.contains(where: {
                  let v = $0.value
                  return v < 0x20 && v != 9 || (0x7f...0x9f).contains(v) || v == 0x2028 || v == 0x2029
              }) else { fail(65, "invalid_input") }
        let text = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { fail(65, "invalid_input") }
        let normalized = text.precomposedStringWithCompatibilityMapping
        let japaneseScript = normalized.unicodeScalars.contains {
            (0x3041...0x3096).contains($0.value) || (0x30a1...0x30fa).contains($0.value)
                || (0x3400...0x9fff).contains($0.value)
        }
        guard japaneseScript else { fail(65, "japanese_text_required") }
        return text
    }

    static func wav(_ samples: [Float]) -> Data? {
        guard (1...maxFrames).contains(samples.count) else { return nil }
        let length = UInt32(samples.count * 2)
        var output = Data(count: 44 + Int(length))
        let valid = output.withUnsafeMutableBytes { (raw: UnsafeMutableRawBufferPointer) -> Bool in
            let b = raw.bindMemory(to: UInt8.self)
            func tag(_ start: Int, _ s: String) { for (i, c) in s.utf8.enumerated() { b[start + i] = c } }
            func le(_ start: Int, _ v: UInt32, _ n: Int) {
                for i in 0..<n { b[start + i] = UInt8(truncatingIfNeeded: v >> (i * 8)) }
            }
            tag(0, "RIFF"); le(4, 36 + length, 4); tag(8, "WAVE"); tag(12, "fmt ")
            le(16, 16, 4); le(20, 1, 2); le(22, 1, 2); le(24, rate, 4)
            le(28, rate * 2, 4); le(32, 2, 2); le(34, 16, 2); tag(36, "data"); le(40, length, 4)
            var nonzero = false
            for (i, value) in samples.enumerated() {
                guard value.isFinite, abs(value) <= 1 else { return false }
                let sample = Int16((value * 32767).rounded())
                nonzero = nonzero || sample != 0
                le(44 + i * 2, UInt32(UInt16(bitPattern: sample)), 2)
            }
            return nonzero
        }
        return valid ? output : nil
    }

    static func main() {
        guard CommandLine.arguments.count == 1 else { fail(64, "arguments_not_supported") }
        let text = input()
        guard let engine = ChibiEngine() else { fail(69, "voice_unavailable") }
        guard let samples = engine.pcm(text, current: { true }), let output = wav(samples) else {
            fail(70, "speech_failed")
        }
        // The parent must accept a complete successful WAV, never a prefix after cancellation.
        do { try FileHandle.standardOutput.write(contentsOf: output) }
        catch { fail(74, "output_failed") }
    }
}
