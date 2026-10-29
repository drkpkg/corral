#!/bin/bash
# How dnsmasq picks up records that corral writes: hostsdir (inotify) vs SIGHUP vs restart, for
# added, changed and removed names, and for a wildcard (address=/domain/ip).
set -uo pipefail
D=/etc/corral-dns; mkdir -p $D/hosts.d $D/conf.d; rm -f $D/hosts.d/* $D/conf.d/*
cat > $D/dnsmasq.conf <<CONF
port=5300
listen-address=127.0.0.1
bind-interfaces
no-resolv
no-hosts
hostsdir=$D/hosts.d
conf-dir=$D/conf.d,*.conf
pid-file=$D/dnsmasq.pid
CONF
pkill -f "dnsmasq --conf-file=$D" 2>/dev/null; sleep 0.5
dnsmasq --conf-file=$D/dnsmasq.conf; sleep 0.5
q() { r=$(dig +short +time=1 +tries=1 -p 5300 @127.0.0.1 "$1" | tr '\n' ' '); echo "  $1 -> ${r:-NXDOMAIN/none}"; }
hup() { kill -HUP "$(cat $D/dnsmasq.pid)"; sleep 0.5; }
echo "1. new file in hostsdir, no signal";   echo "192.0.2.10 corral.home.test" > $D/hosts.d/corral; sleep 1; q corral.home.test
echo "2. change address in the same file";   echo "192.0.2.11 corral.home.test" > $D/hosts.d/corral; sleep 1; q corral.home.test
echo "3. remove the name from the file";     : > $D/hosts.d/corral; sleep 1; q corral.home.test
echo "4. SIGHUP";                            hup; q corral.home.test
echo "5. new file, then delete it, no signal"; echo "192.0.2.12 gone.home.test" > $D/hosts.d/gone; sleep 1; q gone.home.test; rm $D/hosts.d/gone; sleep 1; q gone.home.test
echo "6. SIGHUP after delete";               hup; q gone.home.test
echo "7. wildcard in conf-dir, SIGHUP";      echo "address=/apps.home.test/192.0.2.10" > $D/conf.d/wild.conf; hup; q shop.apps.home.test
echo "8. --test on a valid config: exit $(dnsmasq --test --conf-file=$D/dnsmasq.conf >/dev/null 2>&1; echo $?)"
echo "address=/broken" > $D/conf.d/bad.conf
echo "9. --test on a broken conf-dir file: exit $(dnsmasq --test --conf-file=$D/dnsmasq.conf >/dev/null 2>&1; echo $?)"; rm $D/conf.d/bad.conf
echo "10. restart"; T0=$(date +%s%N); kill "$(cat $D/dnsmasq.pid)"; while pgrep -f "dnsmasq --conf-file=$D" >/dev/null; do sleep 0.05; done
dnsmasq --conf-file=$D/dnsmasq.conf; until dig +short +time=1 +tries=1 -p 5300 @127.0.0.1 shop.apps.home.test | grep -q .; do sleep 0.05; done
echo "  answering again after $(( ($(date +%s%N)-T0)/1000000 )) ms"; q shop.apps.home.test
echo "11. host-record in conf-dir (A + PTR), SIGHUP"; echo "host-record=gb.home.test,192.0.2.10" > $D/conf.d/hr.conf; hup; q gb.home.test; echo "  PTR: $(dig +short -p 5300 @127.0.0.1 -x 192.0.2.10)"
echo "12. SRV in conf-dir, SIGHUP"; echo "srv-host=_kerberos._udp.home.test,kdc.home.test,88" > $D/conf.d/srv.conf; hup; echo "  SRV: $(dig +short -p 5300 @127.0.0.1 SRV _kerberos._udp.home.test)"
