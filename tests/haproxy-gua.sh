#!/usr/bin/env bash
# Exercise real health checks without contacting a cluster or an external network.
set -euo pipefail
cd "$(dirname "$0")/../system/haproxy-ingress"
image="haproxytech/kubernetes-ingress:$(yq -r .controller.image.tag values.yaml)"
docker run --rm -i --network none --cap-add NET_ADMIN --entrypoint sh \
  -v "$PWD/resources/prefer-gua.lua:/etc/haproxy/prefer-gua.lua:ro" "$image" -es <<'TEST'
ip -6 addr add 2001:db8::1/128 dev lo
cat >/tmp/main.cfg <<'CFG'
global
  stats socket /tmp/test.sock level admin
defaults
  mode http
  timeout client 2s
  timeout server 2s
  timeout connect 500ms
frontend fe
  bind 127.0.0.1:8000
  default_backend test_svc_app
backend test_svc_app
  balance roundrobin
  server v4 127.0.0.1:8001 check inter 100ms
  server v6 [2001:db8::1]:8002 check inter 100ms
backend solo_svc_app
  server spare 127.0.0.1:8001 disabled
  server solo [2001:db8::1]:8002
backend other
  server ipv4 127.0.0.1:8001
  server untouched [2001:db8::1]:8002
frontend v4
  bind 127.0.0.1:8001
  http-request return status 200 content-type text/plain string v4
frontend v6
  bind [2001:db8::1]:8002
  http-request return status 200 content-type text/plain string v6
CFG
printf 'global\n  lua-load /etc/haproxy/prefer-gua.lua\n' >/tmp/aux.cfg
haproxy -db -f /tmp/main.cfg -f /tmp/aux.cfg &
cli() { echo "$1" | socat - /tmp/test.sock; }
check() {
  for i in $(seq 1 50); do
    sleep 0.1
    [ -S /tmp/test.sock ] || continue
    if cli "show stat" | awk -F, '$1=="test_svc_app" && $2=="v6"{print $18,$19}' | grep -qx "$1"; then return; fi
  done
  exit 1
}
check 'UP 256'
cli 'show stat' | awk -F, '$2=="solo" || $2=="untouched" {print $2,$19; if ($19==1) n++} END {exit n!=2}'
count=$(curl -fsS 'http://127.0.0.1:8000/?[1-514]' | grep -o v6 | wc -l)
echo "IPv6 responses: $count/514"
[ "$count" -ge 500 ]
cli 'disable frontend v6'
check 'DOWN 256'
[ "$(curl -fsS 127.0.0.1:8000)" = v4 ]
cli 'enable frontend v6'
check 'UP 256'
cli 'set server test_svc_app/v6 addr 127.0.0.1 port 8001'
check 'UP 1'
cli 'set server test_svc_app/v6 addr 2001:db8::1 port 8002'
check 'UP 256'
TEST
