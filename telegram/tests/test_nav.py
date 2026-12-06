"""The callback_data grammar: encoders, back tokens and the parser."""

import hashlib

import pytest

from wm_telegram import nav

BIG = nav.ID_MAX
HASH = "0123456789"


def encoded(s=7, mid=3, b="h", f="n", m=0, p=2, h="abcdef0123", c="r", n=1, k="d", t=5):
    """(data, expected prefix, expected args) for every encoder."""
    return [
        (nav.home(), "h", {}),
        (nav.new_prompt(), "nw", {}),
        (nav.NOP, "nop", {}),
        (nav.sessions(f, m, p), "sl", {"f": f, "m": m, "p": p}),
        (nav.card(s, b), "s", {"s": s, "b": b}),
        (nav.send_card(s), "sc", {"s": s}),
        (nav.stop(s, b), "sx", {"s": s, "b": b, "confirm": False}),
        (nav.stop(s, b, confirm=True), "sxc", {"s": s, "b": b, "confirm": True}),
        (nav.resume_now(s, b), "rn", {"s": s, "b": b}),
        (nav.archive(s, b), "sa", {"s": s, "b": b}),
        (nav.unarchive(s, b), "su", {"s": s, "b": b}),
        (nav.resume_prompt(s), "rp", {"s": s}),
        (nav.type_prompt(s), "tp", {"s": s}),
        (nav.resume_reply(s), "rr", {"s": s}),
        (nav.machines(), "ml", {}),
        (nav.machine(mid), "m", {"mid": mid}),
        (nav.watchdog(mid, c), "wd", {"mid": mid, "c": c, "confirm": False}),
        (nav.watchdog(mid, c, confirm=True), "wdc", {"mid": mid, "c": c, "confirm": True}),
        (nav.update_prompt(mid), "wu", {"mid": mid}),
        (nav.history(mid, p), "hm", {"mid": mid, "p": p}),
        (nav.history(0, p), "hm", {"mid": 0, "p": p}),
        (nav.history_item(mid, h, p), "hi", {"mid": mid, "h": h, "p": p}),
        (nav.history_go(mid, h), "hg", {"mid": mid, "h": h}),
        (nav.settings(), "cf", {}),
        (nav.settings_quiet(n), "cf", {"n": n}),
        (nav.settings_kind(k), "cf", {"k": k}),
        (nav.settings_watching(), "cf", {"w": "w"}),
        (nav.schedules(p), "tl", {"p": p}),
        (nav.schedule(t, p), "t", {"t": t, "p": p}),
        (nav.schedule_enable(t, p, False), "te", {"t": t, "p": p, "enabled": False}),
        (nav.schedule_enable(t, p, True), "te", {"t": t, "p": p, "enabled": True}),
        (nav.schedule_run(t, p), "tr", {"t": t, "p": p, "confirm": False}),
        (nav.schedule_run(t, p, confirm=True), "trc", {"t": t, "p": p, "confirm": True}),
        (nav.schedule_delete(t, p), "td", {"t": t, "p": p, "confirm": False}),
        (nav.schedule_delete(t, p, confirm=True), "tdc", {"t": t, "p": p, "confirm": True}),
        (nav.schedule_presets(s, b), "ts", {"s": s, "b": b}),
        (nav.schedule_preset(s, "w"), "tsp", {"s": s, "k": "w"}),
        (nav.command_details(t), "wo", {"id": t}),
        (nav.event_details(t), "we", {"id": t}),
        (nav.topic(s), "tt", {"s": s}),
        (nav.continue_as(s, 3), "pa", {"s": s, "a": 3}),
        (nav.continue_in_panel(s, b), "cp", {"s": s, "b": b}),
        (nav.continue_in_panel(s, b, confirm=True), "cpc", {"s": s, "b": b}),
        (nav.continue_on_mac(s, b), "mc", {"s": s, "b": b}),
        (nav.continue_on_mac_after(s, b), "mca", {"s": s, "b": b}),
        (nav.continue_on_mac_now(s, b), "mci", {"s": s, "b": b}),
    ]


BACKS = [nav.back_home(), nav.back_list("e", 0, 0), nav.back_list("a", 12, 3),
         nav.back_machine(5)]


@pytest.mark.parametrize("b", BACKS)
def test_every_encoder_round_trips_through_parse(b):
    cases = encoded(b=b)
    for f in nav.FILTERS:
        cases += encoded(f=f, b=b)[3:4]
    for c in nav.WATCHDOG:
        cases += encoded(c=c)[14:16]
    for k in nav.KINDS:
        cases += encoded(k=k)[25:26]
    for n in range(4):
        cases += encoded(n=n)[24:25]
    for code in nav.PRESETS:
        cases.append((nav.schedule_preset(7, code), "tsp", {"s": 7, "k": code}))
    for data, prefix, args in cases:
        assert nav.parse(data) == nav.Route(prefix, args), data
        assert data.split(":", 1)[0] == prefix


def test_every_encoder_stays_under_64_bytes_at_the_largest_ids():
    longest_back = nav.back_list("a", BIG, 99)
    cases = encoded(s=BIG, mid=BIG, b=longest_back, m=BIG, p=99, h="f" * 10, t=BIG)
    for data, prefix, args in cases:
        assert len(data.encode("utf-8")) < nav.MAX_BYTES, data
        assert nav.parse(data) == nav.Route(prefix, args)
    assert len(nav.switch_cancel(BIG).encode()) < nav.MAX_BYTES
    # the longest is a stop confirm with a list back token, well inside the limit
    assert max(len(d) for d, _, _ in cases) == len(f"sxc:{BIG}:{longest_back}") == 31


@pytest.mark.parametrize("data", [
    "", ":", "x", "hh", "h:", "h:1", "nw:1", "nop:", "zz:1", "ans:1:2:x", "ns:m1", "sw:1:2",
    "swx", "swx:1",
    # ids: zero where an id is required, too long, past int4, signs, spaces, non-ASCII digits
    "s:0:h", "s:12345678901:h", "s:2147483648:h", "s:-1:h", "s:+1:h", "s: 1:h", "sc:١",
    "m:0", "wu:0", "hi:0:0123456789:0", "hg:0:0123456789",
    "wo", "wo:", "wo:0", "wo:2147483648", "wo:1:2", "we:", "we:0", "we:x", "we:1:h",
    # back tokens
    "s:1:", "s:1:x", "s:1:hm", "s:1:lz.0.0", "s:1:la.0", "s:1:la.0.100", "s:1:m0",
    "s:1:m2147483648", "s:1:la.2147483648.0", "sx:1:la.0.0.0",
    # arity
    "s:1", "s:1:h:2", "sl:a:0", "sl:a:0:0:0", "sx:1", "rn:1", "hm:1", "hi:1:0123456789",
    # filters, pages, hashes, codes
    "sl:z:0:0", "sl:A:0:0", "sl:a:0:100", "hm:1:123", "hi:1:012345678:0", "hi:1:0123456789a:0",
    "hi:1:ABCDEF0123:0", "hg:1:g123456789", "wd:1:x", "wdc:1:", "wd:1:rr",
    "cf:q:4", "cf:q:", "cf:k:z", "cf:k:", "cf:x:1", "cf:q:1:2", "cf:w:1", "cf:ww",
    # schedules: an id is required, pages are two digits, te names 0 or 1, presets are dwmh
    "tl", "tl:", "tl:100", "tl:a", "t:0:0", "t:1", "t:1:0:0", "t:2147483648:0", "te:1:0",
    "te:1:0:2", "te:1:0:", "tr:1", "trc:0:0", "td:1:100", "tdc:1:0:1", "ts:1", "ts:1:x",
    "ts:0:h", "tsp:1", "tsp:1:x", "tsp:1:dd", "tsp:0:d", "tsp:1:d:h",
    # a resume carries no model
    "rn:1:h:", "rn:1:h:x", "rn:1:h:os", "rn:1:h:O", "rn:1:h:o:o",
    # overlong
    "s:1:h" + "0" * 60, "h" * 64,
    # the card's Topic button
    "tt", "tt:", "tt:0", "tt:2147483648", "tt:1:h",
])
def test_parse_refuses_garbage_overlong_ids_and_unknown_prefixes(data):
    with pytest.raises(ValueError):
        nav.parse(data)


def test_resume_now_carries_no_model():
    assert nav.parse(nav.resume_now(7, "h")).args == {"s": 7, "b": "h"}
    assert not hasattr(nav, "MODELS")
    for bad in ("rn:7:h:o", "rn:7:h:s", "rn:7:h:opus"):
        with pytest.raises(ValueError):
            nav.parse(bad)


def test_continue_as_carries_the_session_and_the_account():
    longest = nav.continue_as(BIG, 9999)
    assert len(longest.encode()) < nav.MAX_BYTES
    assert nav.parse(longest) == nav.Route("pa", {"s": BIG, "a": 9999})
    for bad in ("pa:7", "pa:7:", "pa:7:0", "pa:0:3", "pa:7:10000", "pa:7:x", "pa:7:3:h",
                f"pa:{BIG + 1}:3"):
        with pytest.raises(ValueError):
            nav.parse(bad)


def test_the_mac_switch_warning_of_a_paused_notice_carries_the_session_and_the_account():
    longest = nav.continue_as_confirm(BIG, 9999)
    assert len(longest.encode()) < nav.MAX_BYTES
    assert nav.parse(longest) == nav.Route("pac", {"s": BIG, "a": 9999})
    assert nav.parse(nav.continue_as_cancel(BIG)) == nav.Route("pax", {"s": BIG})
    for bad in ("pac:7", "pac:7:0", "pac:0:3", "pac:7:10000", "pax", "pax:", "pax:0", "pax:7:3",
                f"pax:{BIG + 1}"):
        with pytest.raises(ValueError):
            nav.parse(bad)


def test_watchdog_is_a_settings_kind():
    assert nav.KINDS["w"] == "watchdog"
    assert nav.parse(nav.settings_kind("w")) == nav.Route("cf", {"k": "w"})


def test_parse_refuses_what_is_not_a_string():
    with pytest.raises(ValueError):
        nav.parse(None)


def test_back_tokens_name_their_targets():
    assert nav.back_home() == "h" and nav.back_target("h") == "h"
    assert nav.back_list("n", 2, 3) == "ln.2.3"
    assert nav.back_target("ln.2.3") == nav.sessions("n", 2, 3) == "sl:n:2:3"
    assert nav.back_target("la.0.0") == "sl:a:0:0"
    assert nav.back_machine(7) == "m7"
    assert nav.back_target("m7") == nav.machine(7) == "m:7"
    for bad in ("", "x", "m0", "lq.0.0", "la.0", "h1"):
        with pytest.raises(ValueError):
            nav.back_target(bad)
    # every Back a card can send parses as a screen route
    for b in BACKS:
        assert nav.parse(nav.back_target(b)).prefix in ("h", "sl", "m")


def test_history_hash_is_ten_hex():
    claude_id = "8f0c6a52-1c2e-4b8e-9a51-2f6f0b1d9e77"
    h = nav.history_hash(claude_id)
    assert h == hashlib.sha256(claude_id.encode()).hexdigest()[:10]
    assert len(h) == 10 and set(h) <= set("0123456789abcdef")
    assert nav.history_hash("another") != h
    assert nav.parse(nav.history_go(1, h)).args["h"] == h


def test_new_callbacks_under_64_bytes():
    longest_back = nav.back_list("x", BIG, 99)
    for data in (nav.archive(BIG, longest_back), nav.unarchive(BIG, longest_back),
                 nav.sessions("x", BIG, 99)):
        assert len(data.encode()) < nav.MAX_BYTES
    # the Details of a watchdog notice: at most 13 bytes
    assert nav.command_details(BIG) == f"wo:{BIG}" and len(nav.command_details(BIG)) == 13
    assert nav.event_details(BIG) == f"we:{BIG}" and len(nav.event_details(BIG)) == 13
    assert nav.parse(nav.command_details(BIG)) == nav.Route("wo", {"id": BIG})
    assert nav.parse(nav.event_details(1)) == nav.Route("we", {"id": 1})
    assert nav.parse(nav.archive(BIG, longest_back)) == nav.Route(
        "sa", {"s": BIG, "b": longest_back})
    assert nav.FILTERS == "anriex"


def test_schedule_kinds_are_settings_kinds():
    assert nav.KINDS["t"] == "schedule" and nav.KINDS["u"] == "schedule_missed"
    assert nav.parse(nav.settings_kind("u")) == nav.Route("cf", {"k": "u"})
    assert nav.PRESETS == "dwmh"


def test_handoff_callbacks_fit_64_bytes():
    nine = 123456789
    longest_back = nav.back_list("a", BIG, 99)
    for s, b in ((nine, longest_back), (BIG, longest_back), (nine, nav.back_machine(BIG))):
        for data, prefix in ((nav.continue_in_panel(s, b), "cp"),
                             (nav.continue_in_panel(s, b, confirm=True), "cpc"),
                             (nav.continue_on_mac(s, b), "mc"),
                             (nav.continue_on_mac_after(s, b), "mca"),
                             (nav.continue_on_mac_now(s, b), "mci")):
            assert len(data.encode()) < nav.MAX_BYTES, data
            assert nav.parse(data) == nav.Route(prefix, {"s": s, "b": b})
    for bad in ("cp:7", "cp:7:", "cp:0:h", "cpc:7:x", "mc:7:h:1", "mca:2147483648:h", "mci:7",
                "mc:7:la.0.100"):
        with pytest.raises(ValueError):
            nav.parse(bad)
