import Cocoa

// Keep a single MCP client alive. The only child process is the fixed local
// interpreter. No shell, network endpoint, pasteboard or synthetic events.
final class DirectLink: @unchecked Sendable {
    // Serialize a full request/reply with startup and shutdown. UI actions
    // on the main actor never compete with the worker for the reply buffer.
    private let mutex=NSLock()
    private let task = Process()
    private let input = Pipe(), output = Pipe()
    private var buffered = Data()

    func start() throws {
        mutex.lock()
        defer {mutex.unlock()}
        let home = FileManager.default.homeDirectoryForCurrentUser
        let root = home.appendingPathComponent(".local/share/skydive-riichi")
        let py = root.appendingPathComponent("venv/bin/python")
        guard let client = Bundle.main.url(forResource:"local_human", withExtension:"py"),
              FileManager.default.isExecutableFile(atPath:py.path) else {
            throw Self.failure("找不到本机 human 运行环境。")
        }
        task.executableURL = py
        task.arguments = ["-B", "-u", client.path]
        task.standardInput = input
        task.standardOutput = output
        task.standardError = FileHandle.nullDevice
        task.currentDirectoryURL = root
        task.environment = ["HOME":home.path, "PATH":"/usr/bin:/bin", "PYTHONNOUSERSITE":"1",
                            "PYTHONUTF8":"1", "TMPDIR":NSTemporaryDirectory()]
        try task.run()
    }

    static func failure(_ text: String) -> Error {
        NSError(domain:"RiichiDirect",code:1,userInfo:[NSLocalizedDescriptionKey:text])
    }

    static func parse(_ raw: String) throws -> [String:Any] {
        let text = raw.trimmingCharacters(in:.whitespacesAndNewlines)
        guard !text.isEmpty, text.utf8.count <= 65536 else { throw Self.failure("请填写本巡局面。") }
        let value: [String:Any]
        if text.first == "{" {
            guard let dict = try? JSONSerialization.jsonObject(with:Data(text.utf8)) as? [String:Any] else {
                throw Self.failure("请检查局面 JSON 的双引号、括号和逗号。")
            }
            value = dict
        } else {
            value = ["op":"start","hand":text]
        }
        return value
    }

    func send(_ value:[String:Any]) throws -> [String:Any] {
        mutex.lock()
        defer {mutex.unlock()}
        guard task.isRunning else { throw Self.failure("本地服务未运行，请重新打开雀魂助手。") }
        var packet = try JSONSerialization.data(withJSONObject:value)
        guard packet.count < 65536 else { throw Self.failure("本巡局面超过 64 KB。") }
        packet.append(10)
        try input.fileHandleForWriting.write(contentsOf:packet)
        while !buffered.contains(10) {
            let block = output.fileHandleForReading.availableData
            guard !block.isEmpty, buffered.count<131072 else { throw Self.failure("本机 MCP 连接中断，请核对局面。") }
            buffered.append(block)
        }
        let end = buffered.firstIndex(of:10)!
        let line = buffered.prefix(upTo:end)
        buffered.removeSubrange(...end)
        guard let result = try JSONSerialization.jsonObject(with:line) as? [String:Any] else {
            throw Self.failure("本机 MCP 结果无法解析。")
        }
        return result
    }

    func close() {
        mutex.lock()
        defer {mutex.unlock()}
        try? input.fileHandleForWriting.close()
    }

    static func checkLocal() {
        let link=DirectLink()
        defer {link.close()}
        do {
            try link.start()
            while let text=readLine() {
                let result=try link.send(parse(text))
                let raw=try JSONSerialization.data(withJSONObject:result,options:[.sortedKeys])
                print(String(decoding:raw,as:UTF8.self))
                fflush(stdout)
            }
        } catch {
            fputs(error.localizedDescription+"\n",stderr)
            link.close()
            exit(1)
        }
    }
}
