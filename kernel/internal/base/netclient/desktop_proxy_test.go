package netclient

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"

	"uikana/kernel/internal/base/secrets"
)

func TestDesktopSystemProxyResolvesExternalAndSkipsLoopback(t *testing.T) {
	var calls atomic.Int32
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls.Add(1)
		var request struct{ URL string }
		if r.Method != http.MethodPost || r.Header.Get("Authorization") != "Bearer resolver-fixture" ||
			json.NewDecoder(r.Body).Decode(&request) != nil || request.URL != "https://example.test/a" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		_, _ = fmt.Fprint(w, `{"proxy":"http://127.0.0.1:7890"}`)
	}))
	defer server.Close()
	t.Setenv("UIKANA_PROXY_RESOLVER_URL", server.URL)
	t.Setenv(proxyResolverToken, "resolver-fixture")
	proxy, err := ProxyFunc(ProxySpec{Mode: ModeAuto})
	if err != nil {
		t.Fatal(err)
	}
	loopback, _ := http.NewRequest(http.MethodGet, "http://127.0.0.1:8000/", nil)
	if found, err := proxy(loopback); err != nil || found != nil || calls.Load() != 0 {
		t.Fatalf("loopback route = %v, %v, resolver calls = %d", found, err, calls.Load())
	}
	external, _ := http.NewRequest(http.MethodGet, "https://example.test/a", nil)
	found, err := proxy(external)
	if err != nil || found == nil || found.String() != "http://127.0.0.1:7890" {
		t.Fatalf("external route = %v, %v", found, err)
	}
	for _, item := range secrets.ProcessEnv() {
		if strings.HasPrefix(item, proxyResolverToken+"=") {
			t.Fatal("host resolver token escaped into a subprocess")
		}
	}
}
