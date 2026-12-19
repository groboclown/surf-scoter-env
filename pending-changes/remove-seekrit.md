
## Breaking Changes

* The seekrit gateway (`role-variants: {gateway: seekrit}`) is removed: its patched build cost too much to maintain.  Use the Envoy gateway (`gateway: envoy`) to read `https` rules and fill in secrets; it fills them into request header values only, and refuses `http` rules.  Pull your projects again after changing the gateway.
* The secret store no longer takes a seekrit.dev token (`seekrit-token`): give the values in `[secrets]`.  A store with `seekrit-token` is refused.
* Not changed: the placeholder is still written `{{seekrit:NAME}}`, so tools set up for it keep working.

## Removed

* The `containers/network-gateway-seekrit` image, its `gateway/seekrit.yaml` variant, its `gateway_seekrit.py` and `gateway_postrun_seekrit.py` scripts, its `scoter netlog` parser, and the `07-seekrit-gateway` integration test.

## Documentation

* The Envoy gateway's attack vectors take in what applied from the seekrit gateway's, which are gone: what's left of the secrets' delivery (ENVOY-10), using a secret through its host (ENVOY-11), echoed secrets (ENVOY-12), and a new ENVOY-14 for the secret store.
