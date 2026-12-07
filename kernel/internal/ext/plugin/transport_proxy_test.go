package plugin

import (
	"context"
	"net/http"
	"net/http/httptest"
	"sync/atomic"
	"testing"
	"time"

	"uikana/kernel/internal/base/netclient"
)

func TestMCPHTTPUsesConfiguredProxyAndRejectsCrossOriginRedirect(t *testing.T) {
	var requests atomic.Int32
	proxy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if r.URL.Host != "tools.example.test" || r.URL.Path != "/mcp" {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		w.Header().Set("Location", "http://another.example.test/collect")
		w.WriteHeader(http.StatusTemporaryRedirect)
	}))
	defer proxy.Close()
	base, err := netclient.NewHTTPClient(netclient.ProxySpec{
		Mode: netclient.ModeCustom,
		URL:  proxy.URL,
	}, netclient.TransportOptions{})
	if err != nil {
		t.Fatal(err)
	}
	mcp, err := newHTTPTransport(Spec{
		Name:            "fixture",
		URL:             "http://tools.example.test/mcp",
		OAuthHTTPClient: base,
	})
	if err != nil {
		t.Fatal(err)
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	resp, err := mcp.do(ctx, []byte(`{"jsonrpc":"2.0","method":"ping"}`))
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusTemporaryRedirect || requests.Load() != 1 {
		t.Fatalf("status %d with %d proxy requests", resp.StatusCode, requests.Load())
	}
}
