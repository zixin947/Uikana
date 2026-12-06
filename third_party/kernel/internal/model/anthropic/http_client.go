package anthropic

import (
	"net/http"

	"kernel/internal/base/netclient"
	"kernel/internal/contract/provider"
	"kernel/internal/safety/endpointclient"
)

func newHTTPClient(cfg provider.Config) (*http.Client, error) {
	spec, _ := cfg.Extra["proxy_spec"].(netclient.ProxySpec)
	client, err := endpointclient.New(spec, netclient.TransportOptions{ResponseHeaderTimeout: provider.IdleTimeoutFromExtra(cfg.Extra)})
	if err == nil {
		if reject, _ := cfg.Extra["reject_redirects"].(bool); reject {
			client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
		}
	}
	return client, err
}
