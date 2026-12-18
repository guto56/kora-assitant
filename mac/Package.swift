// swift-tools-version:5.9
// App Kora para a barra de cima do macOS. Monte com ./montar.sh (ou o ./kora.sh faz sozinho).
import PackageDescription

let package = Package(
    name: "Kora",
    platforms: [.macOS(.v13)],
    products: [
        .executable(name: "Kora", targets: ["KoraMac"]),
    ],
    targets: [
        // Regras sem tela (pareamento, mensagens, reconexão): testadas com `swift test`.
        .target(name: "KoraCore"),
        // O app: ícone na barra de cima, ilha embaixo do notch, janela do código, Keychain, WebSocket.
        .executableTarget(name: "KoraMac", dependencies: ["KoraCore"]),
        .testTarget(name: "KoraCoreTests", dependencies: ["KoraCore"]),
    ]
)
