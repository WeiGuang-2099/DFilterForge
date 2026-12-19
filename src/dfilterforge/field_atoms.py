"""The unseen-field atoms of the field generalization set B.

Each atom is a predicate on a field that no training atom uses, with two
plain wordings in the style of :mod:`dfilterforge.train_atoms`: plural verb
phrases that complete "packets that ...", none starting with a negation.
The fields were chosen by the rule the field generalization note
registers, from the fields tshark reports on the benchmark recipes: not
one of the training fields, separable between frames by value or
presence, not a shortcut field, not an expert or cross-frame state
field, not a plain alias of a training field, and comparable with the
operators training uses. Nothing here reads evaluator gold, and no
training module may import this one.
"""

from __future__ import annotations

import json
from typing import cast, TypeAlias

from dfilterforge.intent_ir import Operator
from dfilterforge.intent_ir import Predicate
from dfilterforge.intent_ir import ScalarValue
from dfilterforge.train_atoms import Atom

_Value: TypeAlias = ScalarValue | tuple[ScalarValue, ...] | None

# One atom per header line: field, operator and a JSON value (or nothing).
# The next line holds its two wordings. A hexadecimal wording states the
# value tshark shows for the field; the other wording names the bits.
_TABLE = """
mdns exists
  carry mDNS | are multicast DNS (mDNS) messages
data exists
  carry a raw data payload that no dissector decodes | have payload bytes Wireshark leaves undecoded as data
tcp.flags.push eq true
  have the TCP PSH flag set | carry TCP with the push bit on
tcp.flags.push eq false
  are TCP segments with PSH clear | carry TCP with the push bit off
tcp.flags eq 18
  have a TCP flags value of 0x12 | set only the SYN and ACK bits of the TCP flags
tcp.flags eq 16
  have a TCP flags value of 0x10 | set only the ACK bit of the TCP flags
tcp.flags eq 2
  have a TCP flags value of 0x02 | set only the SYN bit of the TCP flags
tcp.flags eq 24
  have a TCP flags value of 0x18 | set only the PSH and ACK bits of the TCP flags
dns.flags eq 256
  have a DNS flags value of 0x0100 | carry the DNS flags word 0x0100
dns.flags eq 33155
  have a DNS flags value of 0x8183 | carry the DNS flags word 0x8183
udp.port eq 53
  use UDP port 53 on either side | have 53 as UDP source or destination port
udp.port eq 5353
  use UDP port 5353 on either side | have 5353 as UDP source or destination port
udp.length lt 30
  have a UDP length under 30 bytes | carry a UDP length field below 30
udp.length ge 46
  have a UDP length of 46 bytes or more | carry a UDP length field of at least 46
ip.len eq 40
  have an IPv4 total length of 40 bytes | carry an IP total length field of 40
ip.len gt 60
  have an IPv4 total length above 60 bytes | carry an IP total length field over 60
frame.len eq 60
  are 60-byte frames on the wire | have a frame length of 60 bytes
frame.len gt 80
  are frames longer than 80 bytes | have a frame length above 80 bytes
"""


def _atom(header: str, wordings: str) -> Atom:
    field, operator, *text = header.split(" ", 2)
    value: object = json.loads(text[0]) if text else None
    first, second = (wording.strip() for wording in wordings.split("|"))
    predicate = Predicate(
        field=field, operator=Operator(operator), value=cast(_Value, value)
    )
    return Atom(predicate, (first, second))


def _parse(table: str) -> tuple[Atom, ...]:
    lines = [line.strip() for line in table.strip().splitlines()]
    return tuple(
        _atom(*lines[index : index + 2]) for index in range(0, len(lines), 2)
    )


FIELD_ATOMS: tuple[Atom, ...] = _parse(_TABLE)
