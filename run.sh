#!/bin/bash
# Local runner: routes API traffic through this VM's egress proxy.
# On a normal machine with direct internet, just run: python3 canonmaxx.py ...
set -e
export HTTP_PROXY=http://hatch-egress-proxy:3128
export HTTPS_PROXY=http://hatch-egress-proxy:3128
export http_proxy=http://hatch-egress-proxy:3128
export https_proxy=http://hatch-egress-proxy:3128
export NO_PROXY=localhost,127.0.0.1
export no_proxy=localhost,127.0.0.1
export SSL_CERT_FILE=/run/hatch/egress-tls/ca-bundle.pem
export REQUESTS_CA_BUNDLE=/run/hatch/egress-tls/ca-bundle.pem
cd "$(dirname "$0")"
exec python3 canonmaxx.py "$@"
