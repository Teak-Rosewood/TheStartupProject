"""Which invoices to report to the Invoice Registration Portal, and what came of it.

Invoices are issued as before; a job reports them afterwards, so a slow or unavailable provider
never holds up a payment. See ``tsp.payments.einvoice`` for the request and the providers.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from tsp.audit import Actor, record
from tsp.db import rescope_all_orgs

from .einvoice import (
    CANCEL_WINDOW,
    DATA_ENTRY_MISTAKE,
    DUPLICATE,
    ORDER_CANCELLED,
    OTHER,
    EInvoiceError,
    EInvoiceIncomplete,
    EInvoiceProvider,
    EInvoiceRejected,
    build_payload,
)
from .gst import EXPORT, IST
from .invoicing import Invoicer
from .models import BillingProfile, Invoice

log = logging.getLogger("tsp.payments.einvoice")

# A refused document is sent again once a day, in case the portal's side was the problem.
RETRY_REJECTED = timedelta(days=1)


def _row(inv: Invoice) -> dict[str, Any]:
    return {c.name: getattr(inv, c.name) for c in Invoice.__table__.columns}


class EInvoicing:
    def __init__(self, invoicer: Invoicer, provider: EInvoiceProvider, *, start: date):
        """Report invoices dated ``start`` (in India) or later; earlier ones are left alone."""
        seller = invoicer.seller
        if not (seller.city and seller.pincode):
            raise ValueError("e-invoicing needs the seller's city and PIN code")
        self.invoicer = invoicer
        self.provider = provider
        self.start = start

    def _since(self) -> datetime:
        return datetime.combine(self.start, time(), IST)

    def reportable(self, inv: Invoice) -> bool:
        """Business and export documents; sales to consumers are not e-invoiced."""
        business = inv.supply_type == EXPORT or bool(inv.buyer.get("gstin"))
        return business and inv.total > 0 and inv.issued_at >= self._since()

    async def register_pending(
        self, session: AsyncSession, *, limit: int = 50, now: datetime | None = None
    ) -> int:
        """Report what is waiting (a job runs this). Returns how many were registered."""
        now = now or datetime.now(UTC)
        await rescope_all_orgs(session)
        waiting = (
            (
                await session.execute(
                    select(Invoice)
                    .where(
                        Invoice.issued_at >= self._since(),
                        Invoice.total > 0,
                        or_(
                            Invoice.supply_type == EXPORT,
                            func.coalesce(Invoice.buyer["gstin"].astext, "") != "",
                        ),
                        or_(
                            Invoice.irn_status.is_(None),
                            and_(
                                Invoice.irn_status == "rejected",
                                Invoice.irn_tried_at <= now - RETRY_REJECTED,
                            ),
                        ),
                    )
                    # Never tried first; "invoice" sorts after "credit_note", so invoices lead.
                    .order_by(
                        Invoice.irn_tried_at.asc().nulls_first(),
                        Invoice.kind.desc(),
                        Invoice.number,
                    )
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            .scalars()
            .all()
        )
        done = 0
        for inv in waiting:
            number = inv.number
            try:
                async with session.begin_nested():
                    done += await self._register(session, inv, now)
            except Exception:
                # Registering again is safe: the portal returns the same IRN.
                log.exception("e-invoice for %s failed", number)
        return done

    async def _register(self, session: AsyncSession, inv: Invoice, now: datetime) -> bool:
        inv.irn_tried_at = now
        original: Invoice | None = None
        try:
            if inv.kind == "credit_note" and inv.original_invoice_id:
                original = await session.get(Invoice, inv.original_invoice_id)
                if original is not None and original.irn_status == "cancelled":
                    raise EInvoiceRejected("the invoice it corrects had its e-invoice cancelled")
                if original is not None and original.irn is None and self.reportable(original):
                    raise EInvoiceIncomplete("waiting for the invoice it corrects")
            await self._complete_parties(session, inv)
            payload = build_payload(
                _row(inv),
                gst_rate=Decimal(inv.seller.get("gst_rate") or self.invoicer.seller.gst_rate),
                original=_row(original) if original is not None else None,
            )
            registration = await self.provider.register(payload)
        except EInvoiceError as e:
            inv.irn_status = "rejected" if isinstance(e, EInvoiceRejected) else None
            inv.irn_error = str(e)[:500]
            log.warning("e-invoice for %s not registered: %s", inv.number, e)
            return False
        inv.irn_status, inv.irn_error = "registered", None
        inv.irn = registration.irn
        inv.irn_ack_no = registration.ack_no
        inv.irn_ack_at = registration.ack_at
        inv.irn_signed_qr = registration.signed_qr
        await self.invoicer.store_pdf(inv, original.number if original is not None else None)
        return True

    async def _complete_parties(self, session: AsyncSession, inv: Invoice) -> None:
        """Add a city or PIN code that was filled in after the invoice was issued. Only for the
        same GSTIN, and only where the invoice has none."""
        profile = await session.get(BillingProfile, inv.org_id)
        current = self.invoicer.seller.party()
        found: dict[str, dict[str, Any]] = {
            "buyer": {"gstin": profile.gstin, "city": profile.city, "pincode": profile.pincode}
            if profile is not None
            else {},
            "seller": current,
        }
        for side, source in found.items():
            party = dict(getattr(inv, side))
            if not party.get("gstin") or party["gstin"] != source.get("gstin"):
                continue
            added = {
                k: source[k] for k in ("city", "pincode") if source.get(k) and not party.get(k)
            }
            if added:
                setattr(inv, side, party | added)

    async def cancel(
        self,
        session: AsyncSession,
        number: str,
        *,
        reason_code: str,
        remark: str,
        actor: Actor,
        request: Any = None,
        now: datetime | None = None,
    ) -> Invoice:
        """Cancel the e-invoice for document ``number``, within 24 hours of its acknowledgement.

        The document number cannot be reported again. No credit note or replacement invoice is
        issued here; agree those with your accountant.
        """
        now = now or datetime.now(UTC)
        if reason_code not in (DUPLICATE, DATA_ENTRY_MISTAKE, ORDER_CANCELLED, OTHER):
            raise EInvoiceError("unknown cancel reason code")
        await rescope_all_orgs(session)
        inv = (
            await session.execute(select(Invoice).where(Invoice.number == number).with_for_update())
        ).scalar_one_or_none()
        if inv is None or inv.irn_status != "registered" or not inv.irn or not inv.irn_ack_at:
            raise EInvoiceError(f"there is no registered e-invoice for {number}")
        if now - inv.irn_ack_at > CANCEL_WINDOW:
            raise EInvoiceError("an e-invoice can only be cancelled within 24 hours")
        await self.provider.cancel(inv.irn, reason_code, remark)
        inv.irn_status, inv.irn_cancelled_at = "cancelled", now
        await record(
            session,
            "billing.einvoice_cancelled",
            actor=actor,
            target=("invoice", inv.id),
            request=request,
            number=inv.number,
            reason_code=reason_code,
            reason=remark,
        )
        original = (
            await session.get(Invoice, inv.original_invoice_id) if inv.original_invoice_id else None
        )
        try:
            await self.invoicer.store_pdf(inv, original.number if original is not None else None)
        except Exception:
            # The portal has cancelled it, so that must be recorded even if the PDF is not redrawn.
            log.exception("could not redraw the PDF of cancelled e-invoice %s", inv.number)
        return inv
