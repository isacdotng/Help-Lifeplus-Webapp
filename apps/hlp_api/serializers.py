from apps.hlp_core.conf import currency


def stage_data(stage):
    return {"id": stage.pk, "number": stage.number, "name": stage.name, "required_contributions": stage.required_contributions, "gross_amount": str(stage.gross_amount), "programme_deduction": str(stage.programme_deduction), "net_payout": str(stage.net_payout), "currency": currency()}


def progress_data(progress):
    return {"id": progress.pk, "stage": stage_data(progress.stage), "required_count": progress.required_count, "current_count": progress.current_count, "status": progress.status, "entered_at": progress.entered_at.isoformat(), "completed_at": progress.completed_at.isoformat() if progress.completed_at else None}


def ledger_data(ledger, *, detail=False):
    data = {"id": ledger.pk, "ledger_number": ledger.ledger_number, "status": ledger.status, "current_stage": stage_data(ledger.current_stage) if ledger.current_stage else None, "created_at": ledger.created_at.isoformat(), "activated_at": ledger.activated_at.isoformat() if ledger.activated_at else None, "completed_at": ledger.completed_at.isoformat() if ledger.completed_at else None}
    if detail:
        data["progress"] = [progress_data(item) for item in ledger.stage_progress.select_related("stage").all()]
    return data


def contribution_data(item):
    return {"id": item.pk, "reference": item.reference, "source_ledger": item.source_ledger.ledger_number, "beneficiary_ledger": item.beneficiary_ledger.ledger_number, "stage": item.stage.name, "amount": str(item.amount), "currency": currency(), "status": item.status, "created_at": item.created_at.isoformat()}


def payout_data(item):
    return {"id": item.pk, "reference": item.reference, "ledger": item.ledger.ledger_number, "stage": item.stage.name, "gross_amount": str(item.gross_amount), "programme_deduction": str(item.programme_deduction), "net_amount": str(item.net_amount), "currency": currency(), "status": item.status, "payment_reference": item.payment_reference, "created_at": item.created_at.isoformat()}
