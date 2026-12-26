from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st
from tsp.payments.gst import (
    EXPORT,
    INTER,
    INTRA,
    STATES,
    financial_year,
    invoice_number,
    split_inclusive,
    state_name,
    state_of_gstin,
    supply_type,
    valid_gstin,
)


def test_gstin_checksum():
    assert valid_gstin("27AAPFU0939F1ZV")  # well-known sample GSTIN
    assert not valid_gstin("27AAPFU0939F1ZW")  # wrong check character
    assert not valid_gstin("27AAPFU0939F1AV") and not valid_gstin("") and not valid_gstin("short")
    assert state_of_gstin("27AAPFU0939F1ZV") == "27"


@pytest.mark.parametrize(
    "when,expected",
    [
        (datetime(2026, 4, 1, 0, 0, tzinfo=UTC), ("2026-27", "2627")),
        (datetime(2027, 3, 31, 12, 0, tzinfo=UTC), ("2026-27", "2627")),
        # 31 March 20:00 UTC is already 1 April 01:30 in India: the new financial year
        (datetime(2027, 3, 31, 20, 0, tzinfo=UTC), ("2027-28", "2728")),
        (datetime(2026, 1, 15, tzinfo=UTC), ("2025-26", "2526")),
    ],
)
def test_financial_year_is_judged_in_ist(when, expected):
    assert financial_year(when) == expected


def test_invoice_number_fits_gst_limit():
    assert invoice_number("INV", "2627", 1) == "INV/2627/000001"
    assert len(invoice_number("INV", "2627", 999999)) <= 16
    with pytest.raises(ValueError, match="16"):
        invoice_number("INVOICE", "2627", 1)


def test_supply_type():
    assert supply_type("29", "IN", "29") == INTRA
    assert supply_type("29", "IN", "27") == INTER
    assert (
        supply_type("29", "IN", None) == INTRA
    )  # consumer with no state: place of supply = supplier
    assert supply_type("29", "US", None) == EXPORT


def test_intra_state_splits_eighteen_percent_evenly():
    t = split_inclusive(11800, 18, INTRA)
    assert (t.taxable, t.cgst, t.sgst, t.igst, t.total) == (10000, 900, 900, 0, 11800)


def test_inter_state_and_export():
    t = split_inclusive(11800, 18, INTER)
    assert (t.taxable, t.cgst, t.sgst, t.igst) == (10000, 0, 0, 1800)
    e = split_inclusive(11800, 18, EXPORT)
    assert (e.taxable, e.igst, e.total) == (11800, 0, 11800)


def test_odd_paisa_stays_in_taxable_so_halves_match():
    t = split_inclusive(10001, 18, INTRA)  # tax 1525.6 -> 1526; half 763
    assert t.cgst == t.sgst == 763 and t.total == 10001


@given(
    gross=st.integers(0, 10**10),
    rate=st.sampled_from([0, 5, 12, 18, 28]),
    supply=st.sampled_from([INTRA, INTER, EXPORT]),
)
def test_parts_always_sum_to_the_amount_charged(gross, rate, supply):
    t = split_inclusive(gross, rate, supply)
    assert t.total == gross
    assert min(t.taxable, t.cgst, t.sgst, t.igst) >= 0
    assert t.cgst == t.sgst


def _gstin(state: str) -> str:
    from payments_support import make_gstin

    return make_gstin(state)


@pytest.mark.parametrize("code", sorted(STATES))
def test_every_state_code_makes_a_valid_gstin_and_resolves_to_a_name(code):
    g = _gstin(code)
    assert valid_gstin(g) and state_of_gstin(g) == code
    assert state_name(code) == STATES[code] and STATES[code]


@pytest.mark.parametrize("code", ["00", "39", "40", "50", "96", "98"])
def test_unknown_state_codes_are_not_gstins(code):
    assert not valid_gstin(_gstin(code))
    assert state_name(code) is None


def test_place_of_supply_for_every_pair_of_states():
    for seller in STATES:
        for buyer in STATES:
            expected = INTRA if seller == buyer else INTER
            assert supply_type(seller, "IN", buyer) == expected
        assert supply_type(seller, "in", None) == INTRA
        assert supply_type(seller, "GB", buyer) == EXPORT


def test_the_state_table_is_sorted_two_digit_codes():
    assert all(len(c) == 2 and c.isdigit() for c in STATES)
    assert list(STATES) == sorted(STATES)
    assert len(set(STATES.values())) == len(STATES)


def test_gstin_rejects_lowercase_whitespace_and_wrong_lengths_but_trims():
    g = _gstin("27")
    assert valid_gstin(f"  {g.lower()} ")
    assert not valid_gstin(g + "0") and not valid_gstin(g[:-1])
    assert not valid_gstin(g[:2] + g[2:7].lower().replace("a", "1") + g[7:])
