package tunnel

import (
	"encoding/json"
	"fmt"
	"net"

	"tailscale.com/net/netmon"
)

// InterfaceSource is implemented by the app: Android 11 no longer lets Go list the network interfaces itself.
type InterfaceSource interface {
	// InterfacesJSON returns a JSON array of the device's interfaces, see androidInterface.
	InterfacesJSON() string
}

type androidInterface struct {
	Name           string   `json:"name"`
	Index          int      `json:"index"`
	MTU            int      `json:"mtu"`
	IsUp           bool     `json:"isUp"`
	IsLoopback     bool     `json:"isLoopback"`
	IsPointToPoint bool     `json:"isPointToPoint"`
	HasMulticast   bool     `json:"hasMulticast"`
	Addresses      []string `json:"addresses"` // CIDR form: 192.168.1.5/24
}

func (i androidInterface) flags() net.Flags {
	var flags net.Flags
	if i.IsUp {
		flags |= net.FlagUp | net.FlagRunning
	}
	if i.IsLoopback {
		flags |= net.FlagLoopback
	}
	if i.IsPointToPoint {
		flags |= net.FlagPointToPoint
	}
	if i.HasMulticast {
		flags |= net.FlagMulticast
	}
	return flags
}

func parseInterfaces(text string) ([]netmon.Interface, error) {
	var listed []androidInterface
	if err := json.Unmarshal([]byte(text), &listed); err != nil {
		return nil, fmt.Errorf("interface list from the app: %w", err)
	}
	interfaces := make([]netmon.Interface, 0, len(listed))
	for _, item := range listed {
		// An empty list, not nil: nil would make netmon ask Go for the addresses, which Android refuses
		addresses := []net.Addr{}
		for _, cidr := range item.Addresses {
			ip, network, err := net.ParseCIDR(cidr)
			if err != nil {
				return nil, fmt.Errorf("address of interface %s: %w", item.Name, err)
			}
			addresses = append(addresses, &net.IPNet{IP: ip, Mask: network.Mask})
		}
		interfaces = append(interfaces, netmon.Interface{
			Interface: &net.Interface{Index: item.Index, MTU: item.MTU, Name: item.Name, Flags: item.flags()},
			AltAddrs:  addresses,
		})
	}
	return interfaces, nil
}
