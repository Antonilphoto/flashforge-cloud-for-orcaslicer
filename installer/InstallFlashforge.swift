import AppKit
import Foundation

let fm = FileManager.default
let profileName = "Flashforge Creator 5 Pro Cloud"
let nativeFiles = ["libDirectCloud.v053.dylib", "libFlashNetwork.dylib", "libpaho-mqtt3cs.1.dylib", "libssl.4.dylib", "libcrypto.4.dylib"]

func dictionary(_ url: URL) throws -> [String: Any] {
    guard fm.fileExists(atPath: url.path) else { return [:] }
    guard let object = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any] else {
        throw NSError(domain: "Конфигурация OrcaSlicer", code: 1,
                      userInfo: [NSLocalizedDescriptionKey: "Некорректный файл: \(url.lastPathComponent)"])
    }
    return object
}

func json(_ dictionary: [String: Any]) throws -> Data {
    try JSONSerialization.data(withJSONObject: dictionary, options: [.prettyPrinted, .sortedKeys])
}

@discardableResult
func install(in home: URL, resources: URL) throws -> URL {
    let root = home.appendingPathComponent("Library/Application Support/OrcaSlicer")
    let config = root.appendingPathComponent("OrcaSlicer.conf")
    let userRoot = root.appendingPathComponent("user")
    let plugin = root.appendingPathComponent("orca_plugins/FlashforgeCloud.py")
    let isUpdate = fm.fileExists(atPath: plugin.appendingPathComponent("FlashforgeCloud.py").path)
    let suppliedProfile = try dictionary(resources.appendingPathComponent("Profile.json"))
    var preferences = try dictionary(config)
    var app = preferences["app"] as? [String: Any] ?? [:]
    app["developer_mode"] = true
    app["use_printer_agents"] = true
    preferences["app"] = app
    var presets = preferences["presets"] as? [String: Any] ?? [:]
    presets["machine"] = profileName
    preferences["presets"] = presets
    var models = preferences["models"] as? [[String: Any]] ?? []
    if !models.contains(where: { $0["model"] as? String == "Flashforge Creator 5 Pro" }) {
        models.append(["model": "Flashforge Creator 5 Pro", "vendor": "Flashforge", "nozzle_diameter": "0.4"])
    }
    preferences["models"] = models

    var jobs: [(URL, Data)] = []
    let payload = resources.appendingPathComponent("Plugin")
    for path in nativeFiles.map({ "DirectCloud/" + $0 }) + ["FlashforgeCloud.py"] {
        jobs.append((plugin.appendingPathComponent(path), try Data(contentsOf: payload.appendingPathComponent(path))))
    }
    if !isUpdate {
        var profileDirs = [userRoot.appendingPathComponent("default/machine/base")]
        if let users = try? fm.contentsOfDirectory(at: userRoot, includingPropertiesForKeys: [.isDirectoryKey], options: [.skipsHiddenFiles]) {
            for user in users where user.lastPathComponent != "default" && user.lastPathComponent != "system" {
                let machines = user.appendingPathComponent("machine")
                var directory: ObjCBool = false
                if fm.fileExists(atPath: machines.path, isDirectory: &directory), directory.boolValue {
                    profileDirs.append(machines)
                }
            }
        }
        for dir in profileDirs {
            let path = dir.appendingPathComponent(profileName + ".json")
            var data = try dictionary(path)
            if data.isEmpty { data = suppliedProfile }
            for field in ["name", "printer_agent", "print_host", "host_type", "printhost_port", "default_print_profile"] {
                data[field] = suppliedProfile[field]
            }
            jobs.append((path, try json(data)))
        }
        jobs.append((config, try json(preferences)))
    }

    let backup = root.appendingPathComponent("FlashforgeCloud Backups/" + UUID().uuidString)
    let oldFiles = try jobs.map { path, _ in
        (path, fm.fileExists(atPath: path.path) ? try Data(contentsOf: path) : nil)
    }

    try fm.createDirectory(at: backup, withIntermediateDirectories: true,
                           attributes: [.posixPermissions: 0o700])
    for (index, previous) in oldFiles.enumerated() {
        guard let data = previous.1 else { continue }
        try data.write(to: backup.appendingPathComponent("\(index)-" + previous.0.lastPathComponent), options: .atomic)
    }
    var completed = 0
    do {
        try fm.createDirectory(at: plugin.appendingPathComponent("PrintHistory"), withIntermediateDirectories: true,
                               attributes: [.posixPermissions: 0o700])
        for (path, data) in jobs {
            try fm.createDirectory(at: path.deletingLastPathComponent(), withIntermediateDirectories: true)
            try data.write(to: path, options: .atomic)
            completed += 1
            if path.pathExtension == "dylib" {
                try fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: path.path)
            }
        }
    } catch {
        for (path, data) in oldFiles.prefix(completed).reversed() {
            if let data { try? data.write(to: path, options: .atomic) }
            else { try? fm.removeItem(at: path) }
        }
        throw error
    }
    return backup
}

func localized(_ value: String) -> String {
    if Locale.preferredLanguages.first?.hasPrefix("ru") == true { return value }
    let translations = [
        "Нужна OrcaSlicer 2.5.3": "OrcaSlicer 2.5.3 required",
        "Установи OrcaSlicer 2.5.3 в папку «Программы» этого Mac.": "Install OrcaSlicer 2.5.3 in Applications on this Mac.",
        "Закрой OrcaSlicer на этом Mac": "Quit OrcaSlicer on this Mac",
        "После выхода через ⌘Q открой установщик снова.": "Quit with Command-Q, then open the installer again.",
        "Установить Flashforge Cloud?": "Install Flashforge Cloud?",
        "При обновлении заменит файлы Flashforge Cloud. При первой установке добавит профиль и включит агенты принтеров.": "Updates replace Flashforge Cloud files. First installation adds the profile and enables printer agents.",
        "Установить": "Install",
        "Отмена": "Cancel",
        "Flashforge Cloud установлен": "Flashforge Cloud installed",
        "В OrcaSlicer открой вкладку C5 Pro и войди в аккаунт Flashforge.": "Open C5 Pro in OrcaSlicer and sign in to Flashforge.",
        "Открыть OrcaSlicer": "Open OrcaSlicer",
        "Закрыть": "Close",
        "OrcaSlicer не открылась": "Could not open OrcaSlicer",
        "Запусти OrcaSlicer из папки «Программы».": "Open OrcaSlicer from Applications.",
        "Установка не завершена": "Installation incomplete"
    ]
    return translations[value] ?? value
}

func dialog(_ title: String, _ detail: String) -> NSAlert {
    let alert = NSAlert()
    alert.messageText = localized(title)
    alert.informativeText = localized(detail)
    return alert
}

let arguments = CommandLine.arguments
if arguments.count == 4 && arguments[1] == "--test-install" {
    do {
        try install(in: URL(fileURLWithPath: arguments[2]), resources: URL(fileURLWithPath: arguments[3]))
        exit(0)
    } catch {
        fputs(error.localizedDescription + "\n", stderr)
        exit(1)
    }
}

let ui = NSApplication.shared
ui.setActivationPolicy(.regular)
ui.activate(ignoringOtherApps: true)
let orca = URL(fileURLWithPath: "/Applications/OrcaSlicer.app")
guard fm.fileExists(atPath: orca.path),
      Bundle(url: orca)?.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String == "2.5.3" else {
    dialog("Нужна OrcaSlicer 2.5.3", "Установи OrcaSlicer 2.5.3 в папку «Программы» этого Mac.").runModal()
    exit(1)
}
if NSWorkspace.shared.runningApplications.contains(where: { $0.bundleURL?.lastPathComponent == "OrcaSlicer.app" }) {
    dialog("Закрой OrcaSlicer на этом Mac", "После выхода через ⌘Q открой установщик снова.").runModal()
    exit(1)
}
let confirm = dialog("Установить Flashforge Cloud?", "При обновлении заменит файлы Flashforge Cloud. При первой установке добавит профиль и включит агенты принтеров.")
confirm.addButton(withTitle: localized("Установить"))
confirm.addButton(withTitle: localized("Отмена"))
guard confirm.runModal() == .alertFirstButtonReturn, let resources = Bundle.main.resourceURL else { exit(0) }

do {
    try install(in: fm.homeDirectoryForCurrentUser, resources: resources)
    let success = dialog("Flashforge Cloud установлен", "В OrcaSlicer открой вкладку C5 Pro и войди в аккаунт Flashforge.")
    success.addButton(withTitle: localized("Открыть OrcaSlicer"))
    success.addButton(withTitle: localized("Закрыть"))
    if success.runModal() == .alertFirstButtonReturn {
        if !NSWorkspace.shared.open(orca) {
            dialog("OrcaSlicer не открылась", "Запусти OrcaSlicer из папки «Программы».").runModal()
        }
    }
} catch {
    dialog("Установка не завершена", error.localizedDescription).runModal()
    exit(1)
}
