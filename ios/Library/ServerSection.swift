import SwiftUI

/// The server's addresses on the settings page. A tap connects to an address; which one is in use shows live.
struct ServerSection: View {
    private enum Activity: Equatable {
        case syncing, adding
        case switching(URL)
    }

    private static let hint = "平时自动选择能用的地址，也可以点一个地址手动连接。地址只在点「同步地址」时从服务器更新；不再用的地址左滑删除。"

    @EnvironmentObject private var model: AppModel
    @ObservedObject private var client: ServerClient
    @ObservedObject private var schemeHandler: LibrarySchemeHandler
    @State private var addresses: [URL]
    @State private var activity: Activity?
    @State private var message: String?
    @State private var isAskingAddress = false
    @State private var typedAddress = ""

    init(connection: Connection) {
        client = connection.client
        schemeHandler = connection.schemeHandler
        _addresses = State(initialValue: connection.client.config.addresses)
    }

    var body: some View {
        Section {
            ForEach(addresses, id: \.self) { address in
                Button { Task { await switchTo(address) } } label: { row(address) }
                    .disabled(activity != nil)
            }
            .onDelete(perform: remove)
            .deleteDisabled(addresses.count <= 1 || activity != nil)
            Button(activity == .syncing ? "正在同步…" : "同步地址") { Task { await sync() } }
                .disabled(activity != nil)
            if !client.config.token.isEmpty {
                Button(activity == .adding ? "正在验证…" : "添加地址") {
                    typedAddress = ""
                    isAskingAddress = true
                }
                .disabled(activity != nil)
            }
            Button("更换服务器", role: .destructive) { model.startServerChange() }
        } header: {
            Text("服务器")
        } footer: {
            Text(message ?? Self.hint)
        }
        .alert("添加地址", isPresented: $isAskingAddress) {
            TextField("192.168.1.8", text: $typedAddress)
                .keyboardType(.URL)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
            Button("添加") { Task { await addTyped() } }
            Button("取消", role: .cancel) {}
        } message: {
            Text("只填 IP，端口默认 \(ServerConfig.defaultPort)，沿用已保存的 token。")
        }
    }

    private func row(_ address: URL) -> some View {
        HStack {
            Text(address.absoluteString).lineLimit(1).foregroundStyle(Color.primary)
            Spacer()
            if let state = state(of: address) { Text(state).foregroundStyle(Color.secondary) }
        }
        .contentShape(Rectangle())
    }

    private func state(of address: URL) -> String? {
        if activity == .switching(address) { return "正在连接…" }
        guard address == client.activeBaseURL else { return nil }
        return schemeHandler.isOffline ? "未连接" : "使用中"
    }

    private func switchTo(_ address: URL) async {
        activity = .switching(address)
        message = nil
        message = Self.message(for: await model.switchTo(address), address: address)
        activity = nil
    }

    private static func message(for answer: PingAnswer, address: URL) -> String {
        switch answer {
        case .library: "已连接到 \(address.absoluteString)，换网络后恢复自动选择"
        case .silent: "\(address.absoluteString) 没有回应：请检查电脑上的书库服务，可能没启动或卡住了"
        case .unreachable where ServerConfig.isTailnetAddress(address):
            "连不上 \(address.absoluteString)：这是 Tailscale 地址，请确认 iPhone 上的 Tailscale App 已连接"
        case .unreachable: "连不上 \(address.absoluteString)"
        }
    }

    private func sync() async {
        activity = .syncing
        message = await syncedMessage()
        addresses = client.config.addresses
        activity = nil
        await model.refreshConnection()
    }

    private func syncedMessage() async -> String {
        guard await client.probe() else { return "同步失败：连不上服务器" }
        guard let reported = await client.fetchReportedAddresses() else { return "同步失败：服务器没有返回地址" }
        let added = client.addAddresses(reported)
        return added > 0 ? "已同步，新增 \(added) 个地址" : "已同步，地址没有变化"
    }

    private func addTyped() async {
        guard let url = ServerConfig.address(fromTyped: typedAddress) else {
            message = "地址无效，应形如 192.168.1.8 或 192.168.1.8:\(ServerConfig.defaultPort)"
            return
        }
        activity = .adding
        message = "正在验证 \(url.absoluteString)…"
        let outcome = await client.addVerifiedAddress(url)
        message = Self.message(for: outcome, address: url)
        addresses = client.config.addresses
        activity = nil
        // The server may have moved: with every old address dead, the new one brings the app back online
        if outcome == .added { await model.refreshConnection() }
    }

    private static func message(for outcome: ServerClient.AddAddressOutcome, address: URL) -> String {
        switch outcome {
        case .added: "已添加 \(address.absoluteString)"
        case .alreadyKnown: "这个地址已经在列表里"
        case .tokenRejected: "token 对这个服务器无效：请用「更换服务器」粘贴含 token 的完整地址"
        case .unreachable: "连不上 \(address.absoluteString)，没有添加"
        case .unexpectedStatus(let status): "服务器返回 \(status)，没有添加"
        }
    }

    private func remove(at offsets: IndexSet) {
        offsets.map { addresses[$0] }.forEach(client.removeAddress)
        addresses = client.config.addresses
    }
}
