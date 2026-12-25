"""Money invariants for any amount and rate, found by hypothesis rather than by example."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st
from tsp.payments.gst import EXPORT, INTER, INTRA, financial_year, split_inclusive

AMOUNT = st.integers(0, 10**10)
RATE = st.sampled_from([0, 5, 12, 18, 28])


@given(AMOUNT, RATE)
def test_intra_and_inter_state_charge_the_same_tax_to_within_one_paisa(gross, rate):
    intra, inter = split_inclusive(gross, rate, INTRA), split_inclusive(gross, rate, INTER)
    assert abs((intra.cgst + intra.sgst) - inter.igst) <= 1
    assert intra.total == inter.total == gross


@given(AMOUNT, RATE)
def test_tax_never_exceeds_its_share_of_the_amount(gross, rate):
    t = split_inclusive(gross, rate, INTER)
    exact = Decimal(gross) * rate / (100 + rate)
    assert abs(Decimal(t.igst) - exact) <= Decimal("0.5")
    assert t.igst <= gross


@given(AMOUNT, RATE)
def test_exports_and_zero_rate_carry_no_tax(gross, rate):
    assert split_inclusive(gross, rate, EXPORT).taxable == gross
    zero = split_inclusive(gross, 0, INTRA)
    assert (zero.cgst, zero.sgst, zero.igst, zero.taxable) == (0, 0, 0, gross)


@given(AMOUNT, AMOUNT, RATE)
def test_a_larger_amount_never_has_less_tax(a, b, rate):
    lo, hi = sorted((a, b))
    assert split_inclusive(lo, rate, INTER).igst <= split_inclusive(hi, rate, INTER).igst


@given(
    st.datetimes(
        min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1), timezones=st.just(UTC)
    )
)
def test_the_financial_year_is_consecutive_years_and_changes_once_a_year(when):
    label, short = financial_year(when)
    start, end = label.split("-")
    assert (int(start) + 1) % 100 == int(end) and short == f"{start[2:]}{end}"
    assert financial_year(when + timedelta(days=366))[0] != label
