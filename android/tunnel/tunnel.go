// Package tunnel puts a Tailscale node inside the library app, so the app reaches its server from outside the home
// network without a second app and without taking Android's VPN slot. Built into an AAR by build.sh.
package tunnel

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log"
	"os"
	"time"

	"github.com/skip2/go-qrcode"
	"tailscale.com/client/local"
	"tailscale.com/envknob"
	"tailscale.com/net/netmon"
	"tailscale.com/tsnet"
)

const statusTimeout = 3 * time.Second

// Node is one running Tailscale node. The app opens it only while it needs it and closes it afterwards.
type Node struct {
	server  *tsnet.Server
	client  *local.Client
	gateway *gateway
}

type status struct {
	State    string `json:"state"`    // ipn.State: NeedsLogin, Starting, Running…
	LoginURL string `json:"loginUrl"` // only while State is NeedsLogin
	Error    string `json:"error"`
}

// Open starts the node with its identity kept in dir. It returns before the node is connected; poll StatusJSON.
func Open(dir, hostname string, source InterfaceSource) (*Node, error) {
	if dir == "" || hostname == "" || source == nil {
		return nil, errors.New("tunnel needs a folder, a host name and an interface source")
	}
	// tsnet uploads its logs to Tailscale unless told not to
	envknob.SetNoLogsNoSupport()
	// Go finds its cache and settings folders through HOME, which Android does not set
	if err := os.Setenv("HOME", dir); err != nil {
		return nil, fmt.Errorf("home folder: %w", err)
	}
	netmon.RegisterInterfaceGetter(func() ([]netmon.Interface, error) {
		return parseInterfaces(source.InterfacesJSON())
	})
	// The login address signs a device in to the tailnet, so it must not reach the log
	server := &tsnet.Server{Dir: dir, Hostname: hostname, UserLogf: func(string, ...any) {}}
	client, err := server.LocalClient()
	if err != nil {
		return nil, errors.Join(fmt.Errorf("start node: %w", err), server.Close())
	}
	gateway, err := startGateway(server.Dial)
	if err != nil {
		return nil, errors.Join(err, server.Close())
	}
	return &Node{server: server, client: client, gateway: gateway}, nil
}

// Port is the loopback port that forwards requests; they need the AccessKey and a target, see gateway.
func (n *Node) Port() int { return n.gateway.port() }

func (n *Node) AccessKey() string { return n.gateway.accessKey }

func (n *Node) status() status {
	ctx, cancel := context.WithTimeout(context.Background(), statusTimeout)
	defer cancel()
	current, err := n.client.StatusWithoutPeers(ctx)
	if err != nil {
		return status{Error: err.Error()}
	}
	return status{State: current.BackendState, LoginURL: current.AuthURL}
}

// StatusJSON describes the node, see status.
func (n *Node) StatusJSON() string {
	text, err := json.Marshal(n.status())
	if err != nil {
		return `{"error":"status not readable"}`
	}
	return string(text)
}

// LoginQR is the login address as a PNG of size × size pixels, to be scanned with a phone.
func (n *Node) LoginQR(size int) ([]byte, error) {
	address := n.status().LoginURL
	if address == "" {
		return nil, errors.New("the node is not waiting for a login")
	}
	return qrcode.Encode(address, qrcode.Medium, size)
}

// NetworkChanged tells the node which interface has the default route now; empty when there is no network.
func (n *Node) NetworkChanged(defaultInterface string) {
	updateDefaultInterface(defaultInterface)
	if monitor, ok := n.server.Sys().NetMon.GetOK(); ok {
		monitor.InjectEvent()
	}
}

func (n *Node) Close() {
	if err := errors.Join(n.gateway.server.Close(), n.server.Close()); err != nil {
		log.Printf("tunnel: close: %v", err)
	}
}
