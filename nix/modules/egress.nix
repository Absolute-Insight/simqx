# Rule 5 / S0 §12.3: the appliance originates nothing. Output policy is drop —
# including DNS — with named allow-list holes punched at commissioning (S0 §2.6).
{ config, lib, ... }:
let
  cfg = config.simqx.network;
  # Family-correct rule: an inet table needs "ip" for v4 and "ip6" for v6 daddr — a
  # v4-only rule for a v6 allow-list entry fails the ruleset load (fail-open, the one
  # thing a default-deny box must never do), so the keyword follows the address.
  allowRule =
    e:
    let
      fam = if lib.hasInfix ":" e.address then "ip6" else "ip";
    in
    "${fam} daddr ${e.address} ${e.protocol} dport ${toString e.port} accept";
in
{
  options.simqx.network.egressAllow = lib.mkOption {
    description = "Commissioned egress allow-list: client DBs, IdP, SMTP, syslog, NTP, PKI, backup target.";
    default = [ ];
    type = lib.types.listOf (
      lib.types.submodule {
        options = {
          # Charset-anchored, not a free-form str: commissioning input is untrusted
          # input to a generated ruleset, and a permissive type (e.g. a bare `str`)
          # would let a value like "1.2.3.4; ip saddr 0.0.0.0/0 accept" splice an
          # arbitrary extra rule into `output`. This pattern admits only IPv4/IPv6
          # literals and CIDR — no whitespace, no semicolons, nothing else can reach
          # the rendered ruleset. `networking.nftables.checkRuleset` (on by default)
          # additionally validates the rendered ruleset at build time, so even a
          # semantically bad-but-charset-valid address fails the build rather than
          # booting with a broken, fail-open firewall.
          address = lib.mkOption {
            type = lib.types.strMatching "[0-9.]+(/[0-9]+)?|[0-9a-fA-F:]+(/[0-9]+)?";
          };
          port = lib.mkOption { type = lib.types.port; };
          protocol = lib.mkOption {
            type = lib.types.enum [
              "tcp"
              "udp"
            ];
          };
        };
      }
    );
  };

  config = {
    networking.firewall.enable = false; # replaced wholesale by the explicit ruleset
    networking.nftables.enable = true;
    networking.nftables.tables.simqx-sealed = {
      family = "inet";
      content = ''
        chain input {
          type filter hook input priority filter; policy drop;
          iifname "lo" accept
          ct state established,related accept
          ct state invalid drop
          tcp dport 22 accept
          ip protocol icmp icmp type echo-request accept
          ip6 nexthdr icmpv6 icmpv6 type { echo-request, nd-neighbor-solicit, nd-neighbor-advert } accept
        }
        chain forward {
          type filter hook forward priority filter; policy drop;
        }
        chain output {
          type filter hook output priority filter; policy drop;
          oifname "lo" accept
          ct state established,related accept
          ${lib.concatMapStringsSep "\n          " allowRule cfg.egressAllow}
          log prefix "simqx-egress-drop " counter drop
        }
      '';
    };
  };
}
