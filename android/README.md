# Android app

WebView shell around `frontend/index.html` with a native caching proxy for offline reading.
Design and decisions: `docs/adr/0005-android-webview-shell-and-fetch-bridge-for-post.md` and `docs/adr/0007-embedded-tailscale-node.md`.
It mirrors the iPhone app in `ios/`.

## Build

Needs JDK 17+, the Android SDK (`ANDROID_HOME`, with `platforms;android-35`, `build-tools;35.0.0` and an `ndk`; built
with NDK 23) and Go 1.27.4+ for the built-in Tailscale tunnel.

```bash
cd android
export ANDROID_HOME=/opt/homebrew/share/android-commandlinetools
tunnel/build.sh                # tunnel/tunnel.aar, only again after a change in tunnel/
./gradlew assembleDebug        # app/build/outputs/apk/debug/app-debug.apk
./gradlew test                 # JVM unit tests
(cd tunnel && go test ./...)   # tests of the tunnel
```

In the emulator run `adb reverse tcp:8765 tcp:8765` and connect to `http://127.0.0.1:8765`: the server then
sees a loopback client, which needs no token (`http://10.0.2.2:8765` arrives as a LAN client and does). On a
phone paste the LAN address the server prints, with its `?token=`.

Install on a phone with `adb install -r app/build/outputs/apk/debug/app-debug.apk`.

## Modules

| Folder | Content |
|---|---|
| `library/` | The whole app except its launcher entry |
| `app/` | The phone app |
| `embedded/` | The library as a second screen inside KOReader, for e-readers: always in e-ink mode, with a bar that leads back to KOReader's shelf |
| `tunnel/` | The built-in Tailscale tunnel, see below |

`./gradlew publishForKoreader` puts `embedded` and what it needs into `embedded/build/repo`, a Maven repository that the
build of KOReader reads.

## Built-in tunnel

`tunnel/` puts a Tailscale node (`tsnet`) inside the app, for e-readers that close the Tailscale app as soon as the library
is opened. It is off until it is switched on in the app's settings. Decisions: `docs/adr/0007-embedded-tailscale-node.md`.

- It contains [Tailscale](https://github.com/tailscale/tailscale) (BSD-3-Clause, © Tailscale Inc & contributors).
- Update: `cd tunnel && go get tailscale.com@latest && go mod tidy && go test ./... && ./build.sh`, then build the app
  again. Do this when Tailscale publishes a security bulletin or the tunnel stops connecting.
- It is built for arm64 only. On another processor the switch shows an error and the rest of the app works.
