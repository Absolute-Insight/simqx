# S0 §14.2 seed: zero non-allow-listed egress, including DNS, proven by planted
# violations — an appliance that can reach out is the failure this test exists to catch.
{ pkgs, modules }:
pkgs.testers.runNixOSTest {
  name = "egress-deny";

  nodes = {
    sealed =
      { ... }:
      {
        imports = modules;
        virtualisation.vlans = [ 1 ];
      };

    allowlisted =
      { nodes, ... }:
      {
        imports = modules;
        virtualisation.vlans = [ 1 ];
        simqx.network.egressAllow = [
          {
            address = nodes.peer.networking.primaryIPAddress;
            port = 80;
            protocol = "tcp";
          }
          # A second, IPv6 entry unrelated to peer's v4 address: proves the family
          # keyword is chosen correctly and the ruleset still loads with a mixed
          # v4/v6 allow-list (an all-v4 rendering of this would fail the build).
          {
            address = "fd00::10";
            port = 443;
            protocol = "tcp";
          }
        ];
      };

    peer =
      { ... }:
      {
        virtualisation.vlans = [ 1 ];
        services.nginx.enable = true;
        services.nginx.virtualHosts.localhost.locations."/".return = "200 'peer-ok'";
        networking.firewall.allowedTCPPorts = [ 80 ];
      };
  };

  testScript =
    { nodes, ... }:
    let
      peerIp = nodes.peer.networking.primaryIPAddress;
    in
    ''
      start_all()
      for m in (sealed, allowlisted, peer):
          m.wait_for_unit("multi-user.target")
      sealed.wait_for_unit("nftables.service")

      # Planted violation 1: outbound HTTP from the sealed node must die.
      sealed.fail("curl --max-time 5 -sSf http://${peerIp}/")

      # Planted violation 2: outbound DNS must die too — DNS is the classic leak.
      sealed.fail("timeout 5 ${pkgs.dnsutils}/bin/dig @${peerIp} example.org")

      # The drop is visible, not silent: the kernel log carries the audit prefix,
      # anchored to the planted HTTP violation's destination port (not just any drop).
      sealed.succeed("journalctl -k --no-pager | grep simqx-egress-drop | grep -q 'DPT=80'")

      # Inbound management SSH still answers (established/related return path works).
      peer.succeed("${pkgs.netcat}/bin/nc -z sealed 22")

      allowlisted.wait_for_unit("nftables.service")

      # A commissioned allow-list entry is the one hole, and it works.
      allowlisted.succeed("curl --max-time 5 -sSf http://${peerIp}/ | grep -q peer-ok")
      # ...and only that hole: a different port on the same peer is still dead — and
      # anchored to our drop chain (not, say, peer's own inbound firewall) by checking
      # the logged destination port.
      allowlisted.fail("timeout 5 ${pkgs.netcat}/bin/nc -z ${peerIp} 443")
      allowlisted.succeed("journalctl -k --no-pager | grep simqx-egress-drop | grep -q 'DPT=443'")

      # The IPv6 allow-list entry rendered with the correct family keyword and the
      # ruleset loaded with it in place.
      allowlisted.succeed("nft list table inet simqx-sealed | grep -q 'ip6 daddr fd00::10'")
    '';
}
