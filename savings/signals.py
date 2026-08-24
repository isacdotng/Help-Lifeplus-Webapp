"""Savings transaction side effects live in ``SavingsTransaction.save``.

Keeping the balance mutation in one place prevents an approved transaction from
being applied twice (once by the model and once by a post-save receiver).
"""
