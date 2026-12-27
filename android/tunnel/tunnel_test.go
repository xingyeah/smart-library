package tunnel

import (
	"context"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
)

const testKey = "test-key"
const libraryTarget = "100.64.0.7:8765"

func TestParseInterfacesKeepsAddressesAndFlags(t *testing.T) {
	parsed, err := parseInterfaces(`[
		{"name":"wlan0","index":5,"mtu":1500,"isUp":true,"hasMulticast":true,"addresses":["192.168.1.5/24"]},
		{"name":"dummy0","index":2,"mtu":1500,"addresses":[]}]`)
	if err != nil {
		t.Fatal(err)
	}
	wlan := parsed[0]
	if wlan.Name != "wlan0" || !wlan.IsUp() || wlan.IsLoopback() || wlan.AltAddrs[0].String() != "192.168.1.5/24" {
		t.Errorf("wlan0 parsed as %+v with %v", wlan.Interface, wlan.AltAddrs)
	}
	if parsed[1].AltAddrs == nil {
		t.Error("an interface without addresses would make Go ask Android for them")
	}
}

func TestParseInterfacesRejectsDamagedInput(t *testing.T) {
	for _, text := range []string{"", "{}", `[{"name":"wlan0","addresses":["nonsense"]}]`} {
		if _, err := parseInterfaces(text); err == nil {
			t.Errorf("accepted %q", text)
		}
	}
}

func TestParseTargetAcceptsOnlyTailnetAddresses(t *testing.T) {
	for _, text := range []string{"192.168.1.5:8765", "8.8.8.8:80", "127.0.0.1:22", "100.64.0.7", "example.com:80", ""} {
		if _, err := parseTarget(text); err == nil {
			t.Errorf("accepted %q", text)
		}
	}
	if _, err := parseTarget(libraryTarget); err != nil {
		t.Error(err)
	}
}

// openGateway returns the gateway's address, with every dial going to library instead of the tailnet.
func openGateway(t *testing.T, library http.HandlerFunc) string {
	t.Helper()
	behind := httptest.NewServer(library)
	t.Cleanup(behind.Close)
	dial := func(ctx context.Context, network, address string) (net.Conn, error) {
		if address != libraryTarget {
			t.Errorf("dialled %s", address)
		}
		return (&net.Dialer{}).DialContext(ctx, network, behind.Listener.Addr().String())
	}
	front := httptest.NewServer(gatewayHandler(testKey, dial))
	t.Cleanup(front.Close)
	return front.URL
}

func send(t *testing.T, url, key, target string) *http.Response {
	t.Helper()
	request, err := http.NewRequest(http.MethodGet, url, nil)
	if err != nil {
		t.Fatal(err)
	}
	request.Header.Set(accessKeyHeader, key)
	request.Header.Set(targetHeader, target)
	request.Header.Set("Cookie", "lib_token=abc")
	response, err := http.DefaultClient.Do(request)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { response.Body.Close() })
	return response
}

func TestGatewayForwardsToTheLibraryWithoutItsOwnHeaders(t *testing.T) {
	url := openGateway(t, func(writer http.ResponseWriter, request *http.Request) {
		if request.Header.Get(accessKeyHeader) != "" || request.Header.Get(targetHeader) != "" {
			t.Error("the gateway's own headers reached the library")
		}
		if request.Host != libraryTarget || request.Header.Get("Cookie") != "lib_token=abc" {
			t.Errorf("host %q cookie %q", request.Host, request.Header.Get("Cookie"))
		}
		io.WriteString(writer, request.URL.String())
	})
	body, err := io.ReadAll(send(t, url+"/api/books?page=2", testKey, libraryTarget).Body)
	if err != nil || string(body) != "/api/books?page=2" {
		t.Errorf("got %q, %v", body, err)
	}
}

func TestGatewayRefusesOtherAppsAndOtherTargets(t *testing.T) {
	url := openGateway(t, func(http.ResponseWriter, *http.Request) { t.Error("request was forwarded") })
	if got := send(t, url, "guess", libraryTarget).StatusCode; got != http.StatusForbidden {
		t.Errorf("wrong key answered %d", got)
	}
	if got := send(t, url, testKey, "192.168.1.1:80").StatusCode; got != http.StatusBadRequest {
		t.Errorf("LAN target answered %d", got)
	}
}
