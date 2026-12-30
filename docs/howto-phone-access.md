# 如何在手机和平板上用书库

让同一个 Wi-Fi 下的手机、平板能打开书库；装了 Tailscale 时出门也能用；装上 iPhone 或 Android app 后可以离线读整本书。

## 前提

- 书库在 Mac 上已经跑起来（`./start.sh`）。
- 手机和 Mac 连着同一个 Wi-Fi。出门使用需要两边都装 Tailscale 并登录同一个账号。
- 服务要监听 `0.0.0.0`：`./start.sh` 默认就是。

## 用浏览器打开

1. 看服务启动时打印的地址：

   ```text
   ▶ 本机访问:  http://127.0.0.1:8765
   ▶ 局域网访问: http://192.168.x.x:8765/?token=... (手机/平板首次打开此地址，之后免口令)
   ▶ Tailscale:  http://100.x.x.x:8765 (App 连上后自动在两个地址间切换)
   ```

   服务在后台运行（输出写进日志）时，口令不会打印出来，地址里显示的是 `<口令见 data/lan_token>`。这时自己读出口令：

   ```bash
   cat data/lan_token
   ```

2. 在手机浏览器里打开 `http://<局域网地址>:8765/?token=<口令>`。

   服务会把口令换成一个一年有效的 Cookie，并跳转到不带口令的地址。之后在这个浏览器里直接打开 `http://<局域网地址>:8765` 就行。

3. 想要接近 app 的体验，可以用浏览器的「添加到主屏幕」。

## 装 iPhone app

需要 Xcode 16 以上，以及在 Xcode 里设置好签名团队。

1. 用 Xcode 打开 `ios/Library.xcodeproj`，选你的 iPhone，运行。
2. 第一次打开时，粘贴服务打印的带 `?token=` 的局域网地址。
3. 装了 Tailscale 的话，app 会记下服务的 Tailscale 地址，在家和出门时自动切换。想自己选，就在「App 设置」的「服务器」里点一个地址，换网络后恢复自动选择。

在模拟器里连 `http://127.0.0.1:8765` 即可，本机连接不需要口令。

## 装 Android app

需要 JDK 17 以上、Android SDK（含 NDK）和 Go 1.27.4 以上，详见 [android/README.md](../android/README.md)。

1. 编译：

   ```bash
   cd android && tunnel/build.sh && ./gradlew assembleDebug
   ```

2. 安装到手机：

   ```bash
   adb install -r android/app/build/outputs/apk/debug/app-debug.apk
   ```

3. 第一次打开时，粘贴带 `?token=` 的局域网地址。

在模拟器里先运行 `adb reverse tcp:8765 tcp:8765`，再连 `http://127.0.0.1:8765`，这样服务把它当本机连接，不需要口令。直接连 `http://10.0.2.2:8765` 会被当成局域网连接，需要口令。

## 在墨水屏设备上使用（Android）

在 app 的「App 设置」里打开「墨水屏模式」。最低支持 iReader Smart 5C（Android 11，系统 WebView 低于 84）。

- 界面变成黑白，没有动画。
- 阅读时按屏翻页：点左侧或右侧、滑动，或者按音量键、翻页键。点中间出工具栏。左手拿的话，在工具栏的「字体」里把翻页改成「左手」，左右两侧就对调。
- PDF 一屏一整页，工具栏的「进度」里可以改成「适合屏宽」。
- 残影由设备自己的刷新模式处理，app 不主动全刷。
- 读书时 app 被系统关掉（例如切到了 KOReader），重新打开会回到那本书和原来的位置。退回书架后再关，就从首页开始。

开关只对这台设备生效。设计见 [墨水屏模式](designs/eink-mode.md)。

## 在墨水屏设备上从外网访问（Android）

有些阅读器一打开书库就会关掉 Tailscale app，两个 app 没法同时用。这时用书库 app 自带的通道，不需要另装 Tailscale。手机已经装了 Tailscale 的话不用开它。

1. 在家里的 Wi-Fi 下打开「App 设置」，确认「服务器」里有 `100.` 开头的地址；没有就点「同步地址」。仍然没有，说明服务器的 Mac 没开 Tailscale。
2. 打开「外网访问（内嵌 Tailscale）」，用手机扫二维码，登录 Tailscale 并批准这台设备。只需一次。
3. 在 Tailscale 后台限制这台设备（名字是 `library-ereader`），避免设备丢失时别人用它访问你的其他机器。给它加标签 `tag:ereader`，再在访问规则里只放行书库：

   ```json
   {
     "tagOwners": { "tag:ereader": ["autogroup:admin"] },
     "grants": [
       { "src": ["autogroup:member"], "dst": ["*"], "ip": ["*"] },
       { "src": ["tag:ereader"], "dst": ["<书库服务器的 Tailscale 地址>"], "ip": ["tcp:8765"] }
     ]
   }
   ```

   合并进你现有的规则，不要整段覆盖。新网络默认有一条 `"src": ["*"]` 的全放行规则，不删掉它，限制就不起作用。

4. 登录默认 180 天过期，过期后要重新扫码。可以在后台对这台设备关闭过期，但丢失时它不会自动失效，要手动移除。

通道只在书库开着、而且局域网地址 1.5 秒内没有回应时启动；退到后台或熄屏就停。只有书库自己的流量走通道。首次连接服务器仍要在家里完成。

## 离线读书

两个 app 都可以把整本书下载到手机。断网时：

- 下载过的书、看过的页面照常能读；
- 阅读进度先存在手机上，重新连上服务后自动回传；
- 没下载过的书和搜索不可用。

## 验证

- 手机浏览器打开不带口令的地址能看到书架，说明 Cookie 已经设上。
- app 里关掉 Wi-Fi，打开一本下载过的书能读。

## 换口令

口令泄露了，或者想让所有设备重新登录：

```bash
rm data/lan_token
```

然后重启服务，见 [日常维护](howto-maintenance.md)。服务启动时会生成新口令，所有设备上旧的 Cookie 失效，要用新地址重新打开一次。

## 故障排查

| 现象 | 原因和处理 |
|---|---|
| 返回 403：`open the LAN address printed in the server terminal (it carries a token)` | 没带口令或口令不对。用带 `?token=` 的完整地址再开一次；换过口令后旧 Cookie 也会这样 |
| 手机打不开，一直转圈 | 手机和 Mac 不在同一个网络；或者 macOS 防火墙拦了 Python。在「系统设置 › 网络 › 防火墙」里允许它的传入连接 |
| 启动时提示「Tailscale 未运行，外网无法访问」 | Mac 上的 Tailscale 没开或没登录。在家用局域网地址不受影响 |
| Mac 合盖后手机就连不上了 | `start.sh` 用 `caffeinate -s` 阻止睡眠，但只在接着电源时有效。用电池时合盖仍会睡眠 |
| 「外网访问」显示「未登录」 | 登录过期，或者设备在 Tailscale 后台被移除了。在设置里重新扫码 |
| 「外网访问」显示「已连接」，但书库仍是离线 | 服务器的 Mac 没开机、在休眠或没开 Tailscale；或者访问规则没有放行它的 8765 端口 |
| 「外网访问」显示「连接失败」和 `libgojni.so` | 设备的处理器不是 arm64，用不了内嵌通道 |
| app 提示离线，但服务明明在跑 | app 离线时隔一段时间才重新探测一次服务，最长间隔 5 分钟；切换一下网络，或在「App 设置」里点一个服务器地址，会立即重试 |

## 相关

- [HTTP 接口参考](reference-http-api.md)：口令规则
- [系统架构](explanation-architecture.md)：app 的原生代理和离线存储
- [iPhone app 架构决策 (ADR 0004)](adr/0004-ios-scheme-proxy-and-serialized-offline-store.md)、[Android app 架构决策 (ADR 0005)](adr/0005-android-webview-shell-and-fetch-bridge-for-post.md)
