"""The rewording requests and the rules on a rewording's text."""

from __future__ import annotations

import json

import pytest

from dfilterforge import reword
from dfilterforge.completions import CompletionStatusV1
from dfilterforge.completions import CompletionV1
from dfilterforge.generation import GenerationInputV1
from dfilterforge.generation import OutputContractV1
from dfilterforge.generation import prepare_batch
from dfilterforge.generation import RetrievalV1

_SENT = reword.VERSIONS[reword.VERSION]
_SOURCE = "Show the packets that carry DNS and come from UDP port 53."
_RULES = reword.TextRules.over(
    dev_test=["find every slow answer sent back by the old name server today"],
    dev_test_open=["show packets from that server", "udp port 53 only"],
    template=[_SOURCE, "Show the packets that have an IPv4 TTL below 5."],
)


def _reply(content: str) -> CompletionV1:
    return CompletionV1(
        item_id="pool-0001",
        status=CompletionStatusV1.COMPLETED,
        response_text=content,
        latency_ms=1.0,
    )


def test_each_row_draws_three_styles_the_same_way_every_time() -> None:
    styles = reword.draw_styles(200)

    assert styles == reword.draw_styles(200)
    # A pilot draws as the first rows of a longer file do.
    assert styles[:30] == reword.draw_styles(30)
    assert all(len(set(row)) == reword.REWORDINGS for row in styles)
    assert {style for row in styles for style in row} == set(_SENT.styles)
    assert styles[0] == ("ticket", "spoken", "everyday")


def test_the_teacher_sees_a_request_and_its_styles_and_nothing_else() -> None:
    batch = reword.teacher_batch([("pool-0001", _SOURCE), ("pool-0002", "Hi.")])
    system, user = batch.prompts[0].messages
    prefix, _, payload = user.content.partition("\n")

    assert system.content == _SENT.prompt
    assert prefix == "INPUT_JSON"
    assert json.loads(payload) == {
        "request": _SOURCE,
        "styles": [_SENT.styles[name] for name in reword.draw_styles(2)[0]],
    }


def test_a_correction_leaves_an_earlier_runs_filters_as_they_were() -> None:
    written = "mdns.rcode == 0 || tcp.flags.ecn == 1"

    assert (
        reword.renamed(written)
        == "(mdns && dns.flags.rcode == 0) || tcp.flags.ece == 1"
    )
    assert (
        reword.renamed(written, "reword-v1")
        == "(mdns && dns.rcode == 0) || tcp.flags.ece == 1"
    )


def test_the_checker_answers_a_c1_request_for_each_readable_rewording() -> None:
    rows = [("pool-0001", _SOURCE), ("pool-0002", "Show UDP packets.")]
    rewrites = ["DNS from UDP port 53", "two\nlines", " Which packets? "]
    replies = {"pool-0001": _reply(json.dumps({"rewrites": rewrites}))}

    asked = reword.checker_requests(rows, replies, with_sources=False)
    own = reword.checker_requests(rows, replies, with_sources=True)
    batch = reword.checker_batch(asked)

    assert asked == [
        ("pool-0001-1", "DNS from UDP port 53"),
        ("pool-0001-3", "Which packets?"),
    ]
    assert [name for name, _ in own] == [
        "pool-0001-0",
        "pool-0001-1",
        "pool-0001-3",
        "pool-0002-0",
    ]
    assert batch == prepare_batch(
        [
            GenerationInputV1(
                item_id=name, intent=text, user_assumptions=reword.ASSUMPTIONS
            )
            for name, text in asked
        ],
        output_contract=OutputContractV1.DISPLAY_FILTER,
        retrieval=RetrievalV1.NONE,
    )


@pytest.mark.parametrize(
    "content",
    [
        "no JSON here",
        '["a", "b", "c"]',
        '{"rewrites": ["a", "b"]}',
        '{"rewrites": ["a", "b", 3]}',
        '{"rewrites": "abc"}',
    ],
)
def test_a_reply_without_three_rewordings_gives_none(content: str) -> None:
    assert reword.parse_rewordings(_reply(content)) is None
    assert reword.parse_rewordings(None) is None


@pytest.mark.parametrize(
    ("text", "fits"),
    [
        ("DNS answers", True),
        ("Which packets have a TTL of 1?", True),
        ("", False),
        ("?!", False),
        ("two\nlines", False),
        ("caf\u00e9 traffic", False),
        ("word " * 64, True),
        ("word " * 65, False),
        ("a" * 401, False),
    ],
)
def test_a_rewording_is_one_line_field_retrieval_can_read(
    text: str, fits: bool
) -> None:
    assert reword.well_formed(text.strip()) is fits


@pytest.mark.parametrize(
    ("text", "ready", "rule"),
    [
        ("DNS sent from UDP source port 53", True, None),
        ("Anything with ip.ttl under 5", True, "filter_syntax"),
        ("TTL < 5 && DNS", True, "filter_syntax"),
        ("TTL < 5 || DNS", True, "filter_syntax"),
        ("TTL == 5 and DNS", True, "filter_syntax"),
        ("TTL != 5 and DNS", True, "filter_syntax"),
        ("Anything with TCP.flags set", True, "filter_syntax"),
        ("Anything with udp.length set", True, "filter_syntax"),
        ("Anything with dns.id set", True, "filter_syntax"),
        ("Anything with mdns.id set", True, "filter_syntax"),
        ("Anything with eth.src set", True, "filter_syntax"),
        ("Anything with frame.len set", True, "filter_syntax"),
        ("Traffic for host ip.4 alone", True, None),
        ("Traffic to 192.0.2.4. Ip. addresses only", True, None),
        (
            "Every slow answer sent back by the old name server",
            True,
            "dev_test_text",
        ),
        ("Get me packets from that server please", True, None),
        ("Get me packets from that server please", False, "dev_test_text"),
        # Only numbers and protocol names in common: no shared wording.
        ("Is it udp port 53 or not", False, None),
        ("Is it udp port 53 only", False, "dev_test_text"),
        # Two of four runs are the template's, then four of seven.
        ("Show the packets that matter now", True, None),
        (
            "Show the packets that carry DNS today or tomorrow",
            True,
            "template_text",
        ),
    ],
)
def test_the_first_word_run_rule_a_rewording_breaks(
    text: str, ready: bool, rule: str | None
) -> None:
    assert _RULES.broken(text, _SOURCE, ready) == rule


def test_a_rows_own_words_count_as_template_text() -> None:
    source = "Pick out broadcast frames that hold a long payload."

    assert not _RULES.broken("Broadcast frames that hold data", _SOURCE, True)
    assert (
        _RULES.broken("Broadcast frames that hold data", source, True)
        == "template_text"
    )
