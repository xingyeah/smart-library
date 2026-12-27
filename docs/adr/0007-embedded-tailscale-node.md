# 0007：Android app 内嵌 Tailscale 节点

- Status: accepted

## Context

书库在外网靠 Tailscale 访问。有些墨水屏阅读器只让前台 app 活着：打开书库，Tailscale app 就被系统关掉；切回 Tailscale，书库又被关掉。用户改不了这类设备的系统，所以通道只要在另一个 app 里就不可靠。

## Decision

1. **内嵌节点**：用 Tailscale 的 Go 库 `tsnet` 在书库 app 内运行一个节点，由 `gomobile` 编译成 `tunnel.aar`。它在用户态运行，不调用 `VpnService`，不占系统的 VPN 名额。
2. **按需启动**：默认关闭。打开后，只有书库在前台、有网络、局域网地址 1.5 秒内没有回应时才启动；局域网可达、退到后台或熄屏就停。首次登录例外，在家也能扫码。
3. **本机入口**：节点在 `127.0.0.1` 的随机端口转发请求。同一台设备上的其他 app 也能连到这个端口，所以每个请求都要带随机口令，而且只能转发到 Tailscale 地址。
4. **不放密钥**：安装包和仓库里没有登录密钥，用户用手机扫码批准。登录网址不写进日志，也关闭 Tailscale 默认的日志上传。
5. **网卡信息由 Java 提供**：Android 11 起不允许 Go 自己列网卡，经 `netmon.RegisterInterfaceGetter` 传入。

## Considered Options

- **预装 Tailscale app 并设为常驻**：改动最小，但只在能改系统的设备上可行。
- **Tailscale Funnel 或公网服务器**：设备上什么都不用装，但书库会暴露在公网，只靠口令保护。
- **用 `tsnet` 自带的 SOCKS5 代理**：`HttpURLConnection` 只能通过全局 `Authenticator` 提供代理口令，会影响 app 的其他请求。

## Consequences

- 安装包增加约 22 MB，手机也一样，因为只出一个安装包。只编译 arm64。
- 编译 app 需要 Go 和 NDK。`tunnel.aar` 不进仓库，缺少时 Gradle 会提示先运行 `android/tunnel/build.sh`。
- 要自己跟进 Tailscale 的安全更新，见 `android/README.md`。
- 设备丢失时，拿到它的人能进入 Tailscale 网络，所以使用说明要求限制这台设备只能访问书库。
- iPhone app 不受影响。
