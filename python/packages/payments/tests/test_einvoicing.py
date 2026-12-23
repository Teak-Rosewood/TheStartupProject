import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
from payments_support import PLANS, SELLER_GSTIN, captured, make_gstin, signed, staff
from sqlalchemy import select
from tsp.audit import Actor, AuditLog
from tsp.payments import (
    EInvoiceError,
    EInvoiceRejected,
    EInvoiceUnavailable,
    EInvoicing,
    FakeEInvoiceProvider,
    HttpGspProvider,
    Invoice,
    Invoicer,
    Payment,
    Seller,
    export_csv,
)
from tsp.payments.einvoice import EInvoiceIncomplete, build_payload
from tsp.payments.gst import IST

ORG, USER = "org1", "user1"
BUYER_GSTIN = make_gstin("27", "AAACB2222B")  # Maharashtra
FINANCE = Actor("staff1", "finance")


def seller(**kw):
    values = {"city": "Bengaluru", "pincode": "560001"} | kw
    return Seller(
        "Acme Technologies Pvt Ltd",
        SELLER_GSTIN,
        "1 MG Road",
        "29",
        "998314",
        **values,
    )


@pytest.fixture
def provider():
    return FakeEInvoiceProvider()


@pytest.fixture
def irp(pay, store, provider):
    pay.invoicer = Invoicer(seller(), store)
    pay.einvoicing = EInvoicing(pay.invoicer, provider, start=date(2020, 1, 1))
    return pay.einvoicing


async def profile(pay, db, **kw):
    values = {
        "legal_name": "Buyer Pvt Ltd",
        "email": "bills@buyer.in",
        "address": "5 Link Road\nAndheri West",
        "gstin": BUYER_GSTIN,
        "city": "Mumbai",
        "pincode": "400053",
    } | kw
    async with db.session() as s:
        await pay.set_profile(s, ORG, **values)


async def deliver(pay, db, event, event_id):
    body, headers = signed(event, event_id)
    async with db.session() as s:
        return await pay.handle_webhook(s, "razorpay", body, headers)


async def sale(pay, db, payment_id="pay_1", amount=11800):
    """One captured payment, and so one invoice."""
    async with db.session() as s:
        await pay.sync_plans(s, PLANS)
    async with db.session() as s:
        co = await pay.start_checkout(
            s, ORG, "credits_100", user_sub=USER, email="buyer@example.com"
        )
    await deliver(pay, db, captured(payment_id, co.payload["order_id"], amount), f"e_{payment_id}")


async def refund(pay, db, payment_id="pay_1", amount=11800):
    event = {
        "event": "refund.processed",
        "payload": {
            "refund": {
                "entity": {
                    "id": f"rfnd_{payment_id}",
                    "payment_id": payment_id,
                    "amount": amount,
                    "status": "processed",
                }
            }
        },
    }
    await deliver(pay, db, event, f"r_{payment_id}")


async def sweep(irp, db, now=None):
    async with db.session() as s:
        return await irp.register_pending(s, now=now)


async def documents(db):
    async with staff(db) as s:
        rows = (await s.execute(select(Invoice).order_by(Invoice.kind.desc()))).scalars().all()
    return rows


def row(**kw):
    """The columns ``build_payload`` reads, for an invoice inside one state."""
    values = {
        "number": "INV/2627/000001",
        "kind": "invoice",
        "currency": "INR",
        "supply_type": "intra_state",
        "place_of_supply": "29",
        "sac": "998314",
        "description": "Pro (monthly)",
        "issued_at": datetime(2026, 12, 31, 20, 0, tzinfo=UTC),  # 1 January in India
        "seller": seller().party(),
        "buyer": {
            "name": "Buyer Pvt Ltd",
            "gstin": make_gstin("29", "AAACB2222B"),
            "address": "2 Brigade Road",
            "city": "Bengaluru",
            "pincode": "560025",
            "country": "IN",
        },
        "taxable": 10000,
        "cgst": 900,
        "sgst": 900,
        "igst": 0,
        "total": 11800,
    }
    return values | kw


def test_payload_follows_the_portal_schema_in_rupees_and_indian_dates():
    p = build_payload(row(), gst_rate=Decimal(18))
    assert p["Version"] == "1.1" and p["TranDtls"]["SupTyp"] == "B2B"
    assert p["DocDtls"] == {"Typ": "INV", "No": "INV/2627/000001", "Dt": "01/01/2027"}
    assert p["SellerDtls"]["Gstin"] == SELLER_GSTIN and p["SellerDtls"]["Pin"] == 560001
    assert (p["BuyerDtls"]["Pos"], p["BuyerDtls"]["Stcd"], p["BuyerDtls"]["Loc"]) == (
        "29",
        "29",
        "Bengaluru",
    )
    assert p["ValDtls"] == {
        "AssVal": 100.0,
        "CgstVal": 9.0,
        "SgstVal": 9.0,
        "IgstVal": 0.0,
        "TotInvVal": 118.0,
    }
    assert p["ItemList"][0]["GstRt"] == 18.0 and "RefDtls" not in p
    json.dumps(p)  # nothing in it that JSON cannot carry


def test_payload_for_exports_credit_notes_and_what_is_missing():
    abroad = {"name": "Buyer Inc", "address": "1 High Street", "country": "US", "city": "Boston"}
    p = build_payload(
        row(supply_type="export", buyer=abroad, cgst=0, sgst=0, total=10000), gst_rate=Decimal(18)
    )
    assert p["TranDtls"]["SupTyp"] == "EXPWOP"
    buyer = p["BuyerDtls"]
    assert (buyer["Gstin"], buyer["Pos"], buyer["Pin"]) == ("URP", "96", 999999)

    original = row()
    note = build_payload(
        row(kind="credit_note", number="CN/2627/000001"),
        gst_rate=Decimal(18),
        original=original,
    )
    assert note["DocDtls"]["Typ"] == "CRN"
    assert note["RefDtls"]["PrecDocDtls"] == [{"InvNo": "INV/2627/000001", "InvDt": "01/01/2027"}]

    no_city = row()
    no_city["buyer"] = no_city["buyer"] | {"city": None}
    with pytest.raises(EInvoiceIncomplete, match="buyer's city"):
        build_payload(no_city, gst_rate=Decimal(18))
    with pytest.raises(EInvoiceIncomplete, match="foreign currency"):
        build_payload(row(currency="USD"), gst_rate=Decimal(18))


def test_e_invoicing_needs_the_sellers_city_and_pin(store, provider):
    with pytest.raises(ValueError, match="city and PIN"):
        EInvoicing(Invoicer(seller(city=""), store), provider, start=date(2027, 1, 1))


async def test_a_bad_indian_pin_code_is_refused(db, pay):
    with pytest.raises(ValueError, match="PIN"):
        await profile(pay, db, pincode="0123")


async def test_a_business_invoice_is_registered_once_and_its_pdf_redrawn(
    db, pay, irp, store, provider
):
    await profile(pay, db)
    await sale(pay, db)
    [before] = await documents(db)
    assert before.irn is None
    plain = store.files[before.pdf_key]
    assert await sweep(irp, db) == 1
    assert await sweep(irp, db) == 0
    [inv] = await documents(db)
    assert inv.irn_status == "registered" and len(inv.irn) == 64 and inv.irn_error is None
    assert inv.irn_ack_no and inv.irn_ack_at and inv.irn_signed_qr.startswith("FAKE")
    assert store.files[inv.pdf_key] != plain
    assert len(provider.registered) == 1
    sent = provider.payloads[inv.irn]
    assert sent["BuyerDtls"]["Addr1"] == "5 Link Road"
    assert sent["BuyerDtls"]["Addr2"] == "Andheri West"
    assert sent["ValDtls"]["IgstVal"] == 18.0  # another state
    async with staff(db) as s:
        exported = await export_csv(s, inv.fy)
    assert f",{inv.irn},registered" in exported


async def test_consumers_and_invoices_from_before_the_start_date_are_left_alone(
    db, pay, irp, store, provider
):
    await sale(pay, db)  # no billing profile, so no GSTIN
    assert await sweep(irp, db) == 0
    await profile(pay, db)
    await sale(pay, db, "pay_2")
    tomorrow = datetime.now(IST).date() + timedelta(days=1)
    assert await sweep(EInvoicing(pay.invoicer, provider, start=tomorrow), db) == 0
    assert not provider.registered
    assert [d.irn_tried_at for d in await documents(db)] == [None, None]


async def test_a_missing_city_is_recorded_and_picked_up_once_filled_in(db, pay, irp):
    await profile(pay, db, city=None, pincode=None)
    await sale(pay, db)
    assert await sweep(irp, db) == 0
    [inv] = await documents(db)
    assert inv.irn_status is None and "city" in inv.irn_error
    await profile(pay, db)
    assert await sweep(irp, db) == 1
    [inv] = await documents(db)
    assert inv.buyer["city"] == "Mumbai" and inv.irn_error is None


async def test_an_outage_is_retried_at_once_and_a_refusal_a_day_later(db, pay, irp, provider):
    await profile(pay, db)
    await sale(pay, db)
    provider.fail_with = EInvoiceUnavailable("the e-invoice provider answered HTTP 503")
    assert await sweep(irp, db) == 0
    [inv] = await documents(db)
    assert inv.irn_status is None and "503" in inv.irn_error

    provider.fail_with = EInvoiceRejected("GSTIN of the buyer is cancelled")
    assert await sweep(irp, db) == 0
    provider.fail_with = None
    assert await sweep(irp, db) == 0  # refused: not again today
    assert await sweep(irp, db, now=datetime.now(UTC) + timedelta(days=1, minutes=1)) == 1


async def test_a_storage_failure_is_repaired_by_the_next_run(db, pay, irp, store, provider):
    await profile(pay, db)
    await sale(pay, db)
    store.fail = True
    assert await sweep(irp, db) == 0
    [inv] = await documents(db)
    assert inv.irn is None
    store.fail = False
    assert await sweep(irp, db) == 1
    assert len(provider.registered) == 1  # the portal gave back the same IRN


async def test_a_refunds_credit_note_is_registered_after_its_invoice(db, pay, irp, provider):
    await profile(pay, db)
    await sale(pay, db)
    await refund(pay, db)
    assert await sweep(irp, db) == 2
    inv, note = await documents(db)
    sent = provider.payloads[note.irn]
    assert sent["DocDtls"]["Typ"] == "CRN"
    assert sent["RefDtls"]["PrecDocDtls"][0]["InvNo"] == inv.number


async def test_cancelling_within_24_hours_is_audited_and_final(db, pay, irp, provider):
    await profile(pay, db)
    await sale(pay, db)
    await sweep(irp, db)
    [inv] = await documents(db)

    async def cancel(now=None, code="2"):
        async with db.session() as s:
            await irp.cancel(
                s, inv.number, reason_code=code, remark="wrong amount", actor=FINANCE, now=now
            )

    with pytest.raises(EInvoiceError, match="24 hours"):
        await cancel(now=datetime.now(UTC) + timedelta(hours=25))
    with pytest.raises(EInvoiceError, match="reason code"):
        await cancel(code="9")
    await cancel()
    assert provider.cancelled[inv.irn] == ("2", "wrong amount")
    with pytest.raises(EInvoiceError, match="no registered e-invoice"):
        await cancel()
    [inv] = await documents(db)
    assert inv.irn_status == "cancelled" and inv.irn_cancelled_at
    async with staff(db) as s:
        log = (
            await s.execute(select(AuditLog).where(AuditLog.action == "billing.einvoice_cancelled"))
        ).scalar_one()
    assert log.target_id == inv.id
    assert await sweep(irp, db) == 0  # a cancelled number is never sent again

    await refund(pay, db)
    assert await sweep(irp, db) == 0
    _, note = await documents(db)
    assert note.irn_status == "rejected" and "cancelled" in note.irn_error


async def test_a_cancellation_is_recorded_even_if_the_pdf_cannot_be_redrawn(db, pay, irp, store):
    await profile(pay, db)
    await sale(pay, db)
    await sweep(irp, db)
    [inv] = await documents(db)
    store.fail = True
    async with db.session() as s:
        await irp.cancel(s, inv.number, reason_code="4", remark="sent twice", actor=FINANCE)
    [inv] = await documents(db)
    assert inv.irn_status == "cancelled"


async def test_nothing_is_issued_or_changed_when_e_invoicing_is_off(db, pay):
    await profile(pay, db)
    await sale(pay, db)
    async with staff(db) as s:
        assert (await s.execute(select(Payment))).scalar_one().status == "captured"
    [inv] = await documents(db)
    assert pay.einvoicing is None and inv.irn_status is None


# -- the HTTP provider, against a stand-in that answers as the portal does -----------------------

IRN = "a" * 64
DONE = {
    "Irn": IRN,
    "AckNo": 112010036563310,
    "AckDt": "2026-12-22 18:30:00",
    "SignedQRCode": "signed.qr.code",
    "Status": "ACT",
}


def gsp(handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return HttpGspProvider("https://gsp.example/v1/", {"client_id": "abc"}, client=client)


async def test_the_http_provider_registers_and_cancels():
    seen = []

    def handler(request):
        seen.append((request.method, request.url.path, request.headers["client_id"]))
        if request.url.path == "/v1/Invoice/Cancel":
            return httpx.Response(200, json={"Irn": IRN, "CancelDate": "2026-12-22 19:00:00"})
        return httpx.Response(200, json={"Status": 1, "Data": DONE})

    provider = gsp(handler)
    reg = await provider.register({"DocDtls": {}})
    assert (reg.irn, reg.ack_no, reg.signed_qr) == (IRN, "112010036563310", "signed.qr.code")
    assert reg.ack_at == datetime(2026, 12, 22, 13, 0, tzinfo=UTC)  # the portal speaks IST
    await provider.cancel(IRN, "2", "x" * 300)
    assert seen == [
        ("POST", "/v1/Invoice", "abc"),
        ("POST", "/v1/Invoice/Cancel", "abc"),
    ]


async def test_the_http_provider_fetches_a_document_already_registered():
    def handler(request):
        if request.method == "GET":
            assert request.url.path == f"/v1/Invoice/irn/{IRN}"
            return httpx.Response(200, json=DONE)
        return httpx.Response(
            200,
            json={
                "ErrorDetails": [{"ErrorCode": "2150", "ErrorMessage": "Duplicate IRN"}],
                "InfoDtls": [{"InfCd": "DUPIRN", "Desc": {"Irn": IRN}}],
            },
        )

    assert (await gsp(handler).register({})).irn == IRN


@pytest.mark.parametrize(
    "response, error",
    [
        (httpx.Response(200, json={"ErrorDetails": [{"ErrorMessage": "bad PIN"}]}), "bad PIN"),
        (httpx.Response(401, json={}), "401"),
        (httpx.Response(503, text="down"), "503"),
        (httpx.Response(200, text="<html>"), "JSON"),
        (httpx.Response(200, json={"Irn": IRN, "SignedQRCode": "q"}), "incomplete"),
    ],
)
async def test_the_http_provider_tells_refusals_from_outages(response, error):
    kind = EInvoiceRejected if "PIN" in error else EInvoiceUnavailable
    with pytest.raises(kind, match=error):
        await gsp(lambda request: response).register({})


def test_the_http_provider_is_https_only():
    with pytest.raises(ValueError, match="https"):
        HttpGspProvider("http://gsp.example", {})
