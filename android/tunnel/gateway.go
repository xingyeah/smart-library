package tunnel

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"encoding/hex"
	"fmt"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/netip"
	"time"

	"tailscale.com/net/tsaddr"
)

const (
	accessKeyHeader = "X-Tunnel-Key"
	targetHeader    = "X-Tunnel-Target"
	accessKeyBytes  = 32
	headerTimeout   = 10 * time.Second
)

type dialFunc func(ctx context.Context, network, address string) (net.Conn, error)

// gateway forwards the app's requests from a loopback port into the tailnet. Every app on the device can reach
// that port, so each request has to carry the access key, which only this process knows.
type gateway struct {
	listener  net.Listener
	server    *http.Server
	accessKey string
}

func newAccessKey() (string, error) {
	key := make([]byte, accessKeyBytes)
	if _, err := rand.Read(key); err != nil {
		return "", fmt.Errorf("access key: %w", err)
	}
	return hex.EncodeToString(key), nil
}

// parseTarget accepts only tailnet addresses, so the gateway cannot be used to reach anything else.
func parseTarget(text string) (netip.AddrPort, error) {
	target, err := netip.ParseAddrPort(text)
	if err != nil {
		return netip.AddrPort{}, fmt.Errorf("target %q: %w", text, err)
	}
	if !tsaddr.IsTailscaleIP(target.Addr()) {
		return netip.AddrPort{}, fmt.Errorf("target %q is not a Tailscale address", text)
	}
	return target, nil
}

func gatewayHandler(accessKey string, dial dialFunc) http.Handler {
	proxy := &httputil.ReverseProxy{
		Rewrite: func(request *httputil.ProxyRequest) {
			target := request.In.Header.Get(targetHeader)
			request.Out.URL.Scheme = "http"
			request.Out.URL.Host = target
			request.Out.Host = target
			request.Out.Header.Del(accessKeyHeader)
			request.Out.Header.Del(targetHeader)
		},
		Transport: &http.Transport{DialContext: dial, DisableCompression: true},
		ErrorHandler: func(writer http.ResponseWriter, _ *http.Request, err error) {
			log.Printf("tunnel: request failed: %v", err)
			// Without an answer the app treats the address as unreachable, as it does for a direct connection
			panic(http.ErrAbortHandler)
		},
	}
	return http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		if subtle.ConstantTimeCompare([]byte(request.Header.Get(accessKeyHeader)), []byte(accessKey)) != 1 {
			http.Error(writer, "forbidden", http.StatusForbidden)
			return
		}
		if _, err := parseTarget(request.Header.Get(targetHeader)); err != nil {
			http.Error(writer, err.Error(), http.StatusBadRequest)
			return
		}
		proxy.ServeHTTP(writer, request)
	})
}

func startGateway(dial dialFunc) (*gateway, error) {
	accessKey, err := newAccessKey()
	if err != nil {
		return nil, err
	}
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		return nil, fmt.Errorf("gateway port: %w", err)
	}
	server := &http.Server{Handler: gatewayHandler(accessKey, dial), ReadHeaderTimeout: headerTimeout}
	go func() {
		if err := server.Serve(listener); err != http.ErrServerClosed {
			log.Printf("tunnel: gateway stopped: %v", err)
		}
	}()
	return &gateway{listener: listener, server: server, accessKey: accessKey}, nil
}

func (g *gateway) port() int { return g.listener.Addr().(*net.TCPAddr).Port }
