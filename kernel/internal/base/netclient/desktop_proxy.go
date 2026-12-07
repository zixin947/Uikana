package netclient

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"

	"uikana/kernel/internal/base/secrets"
)

const proxyResolverToken = "UIKANA_PROXY_RESOLVER_TOKEN"

// desktopSystemProxy uses the app's Chromium resolver for the system route, including PAC.
// A standalone kernel continues to use its existing environment and platform resolver.
func desktopSystemProxy() func(*http.Request) (*url.URL, error) {
	raw := os.Getenv("UIKANA_PROXY_RESOLVER_URL")
	token := os.Getenv(proxyResolverToken)
	if raw == "" || token == "" {
		return nil
	}
	secrets.RegisterCredentialEnvKeys([]string{proxyResolverToken})
	origin, err := url.Parse(raw)
	if err != nil || origin.Scheme != "http" || origin.Hostname() != "127.0.0.1" || origin.User != nil {
		return func(*http.Request) (*url.URL, error) { return nil, errors.New("invalid system proxy resolver") }
	}
	transport := defaultTransport()
	transport.Proxy = nil
	client := &http.Client{
		Transport:     transport,
		Timeout:       3 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	return func(req *http.Request) (*url.URL, error) {
		host := strings.ToLower(strings.TrimSuffix(req.URL.Hostname(), "."))
		if host == "localhost" || strings.HasSuffix(host, ".localhost") || net.ParseIP(host).IsLoopback() {
			return nil, nil
		}
		destination := *req.URL
		destination.User = nil
		destination.Fragment = ""
		body, err := json.Marshal(map[string]string{"url": destination.String()})
		if err != nil {
			return nil, errors.New("system proxy resolution failed")
		}
		check, err := http.NewRequestWithContext(req.Context(), http.MethodPost, origin.String(), bytes.NewReader(body))
		if err != nil {
			return nil, errors.New("system proxy resolution failed")
		}
		check.Header.Set("Authorization", "Bearer "+token)
		check.Header.Set("Content-Type", "application/json")
		resp, err := client.Do(check)
		if err != nil {
			return nil, errors.New("system proxy resolver unavailable")
		}
		defer resp.Body.Close()
		var route struct{ Proxy string }
		if resp.StatusCode != http.StatusOK || json.NewDecoder(io.LimitReader(resp.Body, 4096)).Decode(&route) != nil {
			return nil, errors.New("system proxy resolution failed")
		}
		if route.Proxy == "" {
			return nil, nil
		}
		proxy, err := url.Parse(route.Proxy)
		if err != nil || (proxy.Scheme != "http" && proxy.Scheme != "https") || proxy.Host == "" {
			return nil, errors.New("invalid system proxy rule")
		}
		return proxy, nil
	}
}
