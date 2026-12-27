package tunnel

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"tailscale.com/net/netns"
	"tailscale.com/tailcfg"
	"tailscale.com/tsnet"
	"tailscale.com/tstest/integration"
	"tailscale.com/tstest/integration/testcontrol"
	"tailscale.com/types/logger"
)

const (
	stateRunning    = "Running"
	stateNeedsLogin = "NeedsLogin"
	nodeTimeout     = 30 * time.Second
)

// hostInterfaces answers like the app does on Android, with the interfaces of the machine running the test.
type hostInterfaces struct{ t *testing.T }

func (h hostInterfaces) InterfacesJSON() string {
	interfaces, err := net.Interfaces()
	if err != nil {
		h.t.Error(err)
	}
	listed := []androidInterface{}
	for _, item := range interfaces {
		addresses, err := item.Addrs()
		if err != nil {
			h.t.Error(err)
		}
		described := androidInterface{
			Name: item.Name, Index: item.Index, MTU: item.MTU,
			IsUp: item.Flags&net.FlagUp != 0, IsLoopback: item.Flags&net.FlagLoopback != 0,
		}
		for _, address := range addresses {
			if network, ok := address.(*net.IPNet); ok {
				described.Addresses = append(described.Addresses, network.String())
			}
		}
		listed = append(listed, described)
	}
	text, err := json.Marshal(listed)
	if err != nil {
		h.t.Error(err)
	}
	return string(text)
}

// startTailnet runs a control server and relay on this machine, so the test needs neither the internet nor an account.
func startTailnet(t *testing.T) *testcontrol.Server {
	t.Helper()
	netns.SetEnabled(false)
	t.Cleanup(func() { netns.SetEnabled(true) })
	control := &testcontrol.Server{
		DERPMap:          integration.RunDERPAndSTUN(t, logger.Discard, "127.0.0.1"),
		DNSConfig:        &tailcfg.DNSConfig{Proxied: true},
		RequireAuth:      true,
		Logf:             logger.Discard,
		AllNodesSameUser: true,
	}
	control.HTTPTestServer = httptest.NewUnstartedServer(control)
	control.HTTPTestServer.Start()
	t.Cleanup(control.HTTPTestServer.Close)
	t.Setenv("TS_CONTROL_URL", control.HTTPTestServer.URL)
	return control
}

func waitForState(t *testing.T, node *Node, want string) status {
	t.Helper()
	deadline := time.Now().Add(nodeTimeout)
	for time.Now().Before(deadline) {
		current := node.status()
		if current.State == want && (want != stateNeedsLogin || current.LoginURL != "") {
			return current
		}
		time.Sleep(50 * time.Millisecond)
	}
	t.Fatalf("node is %+v, want %s", node.status(), want)
	return status{}
}

func openNode(t *testing.T, dir string) *Node {
	t.Helper()
	node, err := Open(dir, "test-ereader", hostInterfaces{t})
	if err != nil {
		t.Fatal(err)
	}
	return node
}

// startLibrary puts a library server on the tailnet and returns its address there.
func startLibrary(t *testing.T, control *testcontrol.Server) string {
	t.Helper()
	server := &tsnet.Server{Dir: t.TempDir(), Hostname: "test-library", UserLogf: logger.Discard}
	t.Cleanup(func() { server.Close() })
	client, err := server.LocalClient()
	if err != nil {
		t.Fatal(err)
	}
	waitForState(t, &Node{server: server, client: client}, stateNeedsLogin)
	control.CompleteAuth((&Node{server: server, client: client}).status().LoginURL)
	ctx, cancel := context.WithTimeout(context.Background(), nodeTimeout)
	defer cancel()
	current, err := server.Up(ctx)
	if err != nil {
		t.Fatal(err)
	}
	listener, err := server.Listen("tcp", ":8765")
	if err != nil {
		t.Fatal(err)
	}
	go http.Serve(listener, http.HandlerFunc(func(writer http.ResponseWriter, request *http.Request) {
		fmt.Fprintf(writer, "library %s", request.URL.Path)
	}))
	return fmt.Sprintf("%s:8765", current.TailscaleIPs[0])
}

func readThrough(t *testing.T, node *Node, target string) string {
	t.Helper()
	url := fmt.Sprintf("http://127.0.0.1:%d/api/ping", node.Port())
	body, err := io.ReadAll(send(t, url, node.AccessKey(), target).Body)
	if err != nil {
		t.Fatal(err)
	}
	return string(body)
}

func TestDeviceLogsInOnceAndReachesTheLibrary(t *testing.T) {
	control := startTailnet(t)
	library := startLibrary(t, control)
	dir := t.TempDir()

	node := openNode(t, dir)
	login := waitForState(t, node, stateNeedsLogin)
	if png, err := node.LoginQR(200); err != nil || len(png) == 0 {
		t.Errorf("no login code: %v", err)
	}
	if !control.CompleteAuth(login.LoginURL) {
		t.Fatalf("control server does not know %s", login.LoginURL)
	}
	waitForState(t, node, stateRunning)
	node.NetworkChanged("")
	if got := readThrough(t, node, library); got != "library /api/ping" {
		t.Errorf("got %q", got)
	}
	node.Close()

	reopened := openNode(t, dir)
	defer reopened.Close()
	started := time.Now()
	waitForState(t, reopened, stateRunning)
	t.Logf("running again after %v", time.Since(started))
	if got := readThrough(t, reopened, library); got != "library /api/ping" {
		t.Errorf("after a restart got %q", got)
	}
}
