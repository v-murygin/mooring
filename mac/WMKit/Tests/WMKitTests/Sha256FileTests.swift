import CryptoKit
import Foundation
import Testing
import WMKit

struct Sha256FileTests {
    private static let hex = String(repeating: "0123456789abcdef", count: 4)

    @Test func oneLineWithTwoSpaces() {
        let parsed = Sha256File.parse("\(Self.hex)  Mooring-0.6.1.dmg\n")
        #expect(parsed?.hex == Self.hex)
        #expect(parsed?.name == "Mooring-0.6.1.dmg")
        // Upper-case hex reads as the same digest.
        #expect(Sha256File.parse("\(Self.hex.uppercased())  Mooring-0.6.1.dmg")?.hex == Self.hex)
    }

    @Test func theNameMustEqualTheDmg() {
        let text = "\(Self.hex)  Mooring-0.6.1.dmg\n"
        #expect(Sha256File.expected(text, dmg: "Mooring-0.6.1.dmg") == Self.hex)
        #expect(Sha256File.expected(text, dmg: "Mooring-0.6.2.dmg") == nil)
        #expect(Sha256File.expected("\(Self.hex)  dist/Mooring-0.6.1.dmg\n", dmg: "Mooring-0.6.1.dmg") == nil)
    }

    @Test(arguments: [
        "",
        "garbage",
        "0123  Mooring-0.6.1.dmg",
        String(repeating: "g", count: 64) + "  Mooring-0.6.1.dmg",
        String(repeating: "a", count: 64) + " Mooring-0.6.1.dmg",
        String(repeating: "a", count: 64) + " *Mooring-0.6.1.dmg",
        String(repeating: "a", count: 64) + "  ",
        String(repeating: "a", count: 64) + "  a.dmg\n" + String(repeating: "b", count: 64) + "  b.dmg\n",
    ])
    func garbageIsNil(text: String) {
        #expect(Sha256File.parse(text) == nil)
    }

    @Test func theDigestIsStreamedOverTheWholeFile() throws {
        let folder = TempFolder()
        let file = folder.file("big.bin")
        // More than one read chunk, so the streaming joins chunks correctly.
        let data = Data((0..<(3 << 20) + 17).map { UInt8(truncatingIfNeeded: $0 &* 31) })
        try data.write(to: file)
        let whole = SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
        #expect(try Sha256File.digest(of: file) == whole)
        let small = folder.file("abc.txt")
        try Data("abc".utf8).write(to: small)
        #expect(try Sha256File.digest(of: small)
            == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    }
}
