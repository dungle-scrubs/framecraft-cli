// framecraft ocr helper: on-device text recognition through Apple Vision.
// Takes one image path, prints one JSON object on stdout:
// {"height":H,"lines":[{"confidence":C,"height":H,"text":"...","width":W,
// "x":X,"y":Y}],"width":W} with top-left origin pixel coordinates.
// Recognition runs on this machine; no network is used.
import Foundation
import Vision
import AppKit

let args = CommandLine.arguments
guard args.count == 2, let image = NSImage(contentsOfFile: args[1]),
      let cg = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("cannot read image\n".data(using: .utf8)!)
    exit(2)
}
let request = VNRecognizeTextRequest()
request.recognitionLevel = .accurate
request.usesLanguageCorrection = false
let handler = VNImageRequestHandler(cgImage: cg, options: [:])
do { try handler.perform([request]) } catch {
    FileHandle.standardError.write("vision failed: \(error)\n".data(using: .utf8)!)
    exit(4)
}
var lines: [[String: Any]] = []
let w = Double(cg.width), h = Double(cg.height)
for obs in request.results ?? [] {
    guard let top = obs.topCandidates(1).first else { continue }
    let b = obs.boundingBox
    lines.append(["text": top.string, "confidence": Double(top.confidence),
                  "x": Double(b.minX) * w, "y": (1 - Double(b.maxY)) * h,
                  "width": Double(b.width) * w, "height": Double(b.height) * h])
}
let out: [String: Any] = ["width": cg.width, "height": cg.height, "lines": lines]
let data = try JSONSerialization.data(withJSONObject: out, options: [.sortedKeys])
FileHandle.standardOutput.write(data)
