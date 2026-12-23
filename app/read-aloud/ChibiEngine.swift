import Foundation
import JavaScriptCore

private let sampleCap = 24_000 * 45

private struct Catalog: Decodable {
    let symbols: [String]
    let pitchValues: Int
    let maxTokens: Int
    let sampleRate: Int
}
private struct Layer: Decodable { let symbols: [String]; let pitch: [Int] }
private struct Utterance: Decodable { let ids: [UInt32]; let stress: [UInt32] }

private func decode<T: Decodable>(_ type: T.Type, _ result: ChibiBytes) -> T? {
    defer { chibi_free_bytes(result) }
    guard let p = result.ptr, result.len > 0, result.len <= 256 * 1024 else { return nil }
    return try? JSONDecoder().decode(type, from: Data(bytes: p, count: result.len))
}

private final class ChibiEngine {
    private let context: JSContext
    private let frontend: JSValue
    private let reader: JSValue
    private let catalog: Catalog
    init?() {
        var blob = ChibiBytes(ptr: nil, len: 0)
        guard chibi_catalog(&blob) == 1, let catalog = decode(Catalog.self, blob),
              catalog.sampleRate == 24_000, catalog.maxTokens > 12,
              let encoded = Data(base64Encoded: embeddedFrontend), encoded.count <= 32_768,
              let source = String(data: encoded, encoding: .utf8),
              let context = JSContext(),
              let frontend = context.evaluateScript(source),
              context.exception == nil,
              let reader = frontend.invokeMethod("reader", withArguments: [catalog.symbols]),
              context.exception == nil, !reader.isUndefined else { return nil }
        self.context = context; self.frontend = frontend; self.reader = reader; self.catalog = catalog
    }
    func pcm(_ text: String, current: () -> Bool) -> [Float]? {
        context.exception = nil
        guard let sentences = frontend.invokeMethod("parts", withArguments: [text])?.toArray() as? [String],
              context.exception == nil, (1...96).contains(sentences.count) else { return nil }
        var audio: [Float] = []
        let deadline = ProcessInfo.processInfo.systemUptime + 5
        func work(_ s: String, _ depth: Int) -> Bool {
            guard current(), depth <= 9, ProcessInfo.processInfo.systemUptime < deadline,
                  let input = frontend.invokeMethod("normal", withArguments: [s])?.toString(),
                  context.exception == nil else { return false }
            if input.isEmpty { return true }
            if input.utf8.count > 1536 {
                guard let parts = frontend.invokeMethod("shorter", withArguments: [s])?.toArray() as? [String],
                      (2...96).contains(parts.count) else { return false }
                return parts.allSatisfy { work($0, depth + 1) }
            }
            let data = Array(input.utf8)
            var raw = ChibiBytes(ptr: nil, len: 0)
            let ok = data.withUnsafeBufferPointer { chibi_read($0.baseAddress!, $0.count, &raw) }
            guard ok == 1, let layer = decode(Layer.self, raw),
                  let result = reader.invokeMethod("fromLayer1",
                    withArguments: [layer.symbols, layer.pitch, catalog.pitchValues]),
                  context.exception == nil, !result.isNull,
                  let rawJSON = frontend.invokeMethod("pack", withArguments: [result])?.toString(),
                  let converted = try? JSONDecoder().decode(Utterance.self, from: Data(rawJSON.utf8)) else { return false }
            if converted.ids.count > catalog.maxTokens - 12 {
                guard let parts = frontend.invokeMethod("shorter", withArguments: [s])?.toArray() as? [String],
                      (2...96).contains(parts.count) else { return false }
                return parts.allSatisfy { work($0, depth + 1) }
            }
            guard !converted.ids.isEmpty, converted.ids.count == converted.stress.count, current() else { return false }
            var pcm = ChibiPCM(ptr: nil, len: 0)
            let made = converted.ids.withUnsafeBufferPointer { ids in
                converted.stress.withUnsafeBufferPointer { pitch in
                    chibi_speak(ids.baseAddress!, pitch.baseAddress!, ids.count, &pcm)
                }
            }
            defer { chibi_free_pcm(pcm) }
            guard made == 1, let p = pcm.ptr, pcm.len > 0, pcm.len <= sampleCap - audio.count,
                  current(), ProcessInfo.processInfo.systemUptime < deadline else { return false }
            audio.append(contentsOf: UnsafeBufferPointer(start: p, count: pcm.len))
            return true
        }
        guard sentences.allSatisfy({ work($0, 0) }), !audio.isEmpty else { return nil }
        let peak = audio.reduce(Float(0)) { max($0, abs($1)) }
        if peak > 1 { for i in audio.indices { audio[i] /= peak } }
        return audio
    }
}
