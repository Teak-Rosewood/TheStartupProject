from pathlib import Path

import pytest
from tsp_api.billing import build_payments, plans_path

GSTIN = "29AAAPL1234C1ZF"  # not checksum-valid on purpose; see the invalid-GSTIN test
BASE = {"RAZORPAY_KEY_ID": "k", "RAZORPAY_KEY_SECRET": "s", "RAZORPAY_WEBHOOK_SECRET": "w"}


def test_no_gateway_means_no_payments():
    assert build_payments({}) is None
    assert build_payments({"RAZORPAY_KEY_ID": "k"}) is None  # half-configured is not configured


def test_razorpay_only_without_seller_has_no_invoicer():
    p = build_payments(BASE)
    assert p is not None and p.default_provider == "razorpay" and p.invoicer is None


def test_razorpay_api_base_defaults_to_razorpay_and_accepts_a_local_stand_in():
    assert build_payments(BASE).provider("razorpay")._base == "https://api.razorpay.com/v1"
    local = build_payments({**BASE, "RAZORPAY_API_BASE": "http://127.0.0.1:4180/v1/"})
    assert local.provider("razorpay")._base == "http://127.0.0.1:4180/v1"
    with pytest.raises(ValueError, match="RAZORPAY_API_BASE"):
        build_payments({**BASE, "RAZORPAY_API_BASE": "http://payments.example.com/v1"})


def test_stripe_can_be_added_and_chosen_as_default():
    p = build_payments(
        {
            **BASE,
            "STRIPE_SECRET_KEY": "sk",
            "STRIPE_WEBHOOK_SECRET": "w",
            "DEFAULT_PAYMENT_PROVIDER": "stripe",
        }
    )
    assert set(p.providers) == {"razorpay", "stripe"} and p.default_provider == "stripe"


def test_stripe_returns_to_the_web_apps_pages_with_full_urls():
    stripe = {"STRIPE_SECRET_KEY": "sk", "STRIPE_WEBHOOK_SECRET": "w"}
    p = build_payments({**stripe, "APP_URL": "https://site.example/"}).provider("stripe")
    assert (p._success, p._cancel) == (
        "https://site.example/app/billing/success",
        "https://site.example/app/billing/cancelled",
    )
    own = build_payments({**stripe, "STRIPE_SUCCESS_URL": "https://x.example/ok"})
    assert own.provider("stripe")._success == "https://x.example/ok"
    assert (
        build_payments(stripe).provider("stripe")._success.startswith("http://localhost:8000/app/")
    )


def test_a_complete_seller_enables_invoicing_and_a_bad_gstin_fails_fast():
    from tests_support import valid_gstin_for

    env = {
        **BASE,
        "SELLER_LEGAL_NAME": "Acme",
        "SELLER_GSTIN": valid_gstin_for("29"),
        "SELLER_ADDRESS": "x",
        "SELLER_STATE_CODE": "29",
        "SELLER_SAC": "998314",
        "SELLER_GST_RATE": "18",
    }
    p = build_payments(env)
    assert p.invoicer is not None and str(p.invoicer.seller.gst_rate) == "18"
    with pytest.raises(ValueError, match="GSTIN"):
        build_payments({**env, "SELLER_GSTIN": GSTIN})


def test_e_invoicing_is_off_by_default_and_a_half_finished_setup_stops_the_app():
    from tests_support import valid_gstin_for

    seller = {
        **BASE,
        "SELLER_LEGAL_NAME": "Acme",
        "SELLER_GSTIN": valid_gstin_for("29"),
        "SELLER_ADDRESS": "1 MG Road",
        "SELLER_STATE_CODE": "29",
        "SELLER_SAC": "998314",
        "SELLER_CITY": "Bengaluru",
        "SELLER_PINCODE": "560001",
    }
    assert build_payments(seller).einvoicing is None
    on = {**seller, "EINVOICE_BASE_URL": "https://gsp.example", "EINVOICE_FROM": "2027-01-01"}
    built = build_payments({**on, "EINVOICE_HEADERS": '{"client_id": "abc"}'}).einvoicing
    assert str(built.start) == "2027-01-01" and built.provider.headers == {"client_id": "abc"}
    for broken, message in (
        ({"EINVOICE_FROM": ""}, "EINVOICE_FROM"),
        ({"SELLER_GSTIN": ""}, "SELLER_"),
        ({"SELLER_CITY": ""}, "city and PIN"),
        ({"EINVOICE_HEADERS": "[1]"}, "EINVOICE_HEADERS"),
        ({"EINVOICE_BASE_URL": "http://gsp.example"}, "https"),
    ):
        with pytest.raises(ValueError, match=message):
            build_payments({**on, **broken})


def test_shipped_plans_file_is_valid():
    from tsp.payments import load_plans

    path = Path(__file__).parents[1] / "plans.toml"
    plans = load_plans(path)
    assert {p.code for p in plans} == {"pro_monthly", "credits_1000"}
    assert (
        plans_path({"TSP_PLANS_FILE": str(path)}) == path
        and plans_path({"TSP_PLANS_FILE": "/nope"}) is None
    )
