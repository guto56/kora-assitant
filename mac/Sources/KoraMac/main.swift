import AppKit

// App só da barra de cima: sem ícone no Dock (LSUIElement no Info.plist; aqui também, para o binário solto dos testes).
let app = NSApplication.shared

// Uma Kora por vez: se já tem outra aberta (mesmo bundle), esta sai quieta.
if let id = Bundle.main.bundleIdentifier {
    let outras = NSRunningApplication.runningApplications(withBundleIdentifier: id)
        .filter { $0.processIdentifier != ProcessInfo.processInfo.processIdentifier }
    if !outras.isEmpty {
        exit(0)
    }
}

// O código solto do main.swift não roda "no ator principal" para o compilador; a tela exige.
MainActor.assumeIsolated {
    let delegado = AppDelegate()
    app.delegate = delegado
    app.setActivationPolicy(.accessory)
    app.run()
    _ = delegado
}
