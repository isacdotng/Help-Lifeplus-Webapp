import re

from django.core.cache import cache

from help_lifeplus.paystack import PaystackError, list_banks, resolve_bank_account


def nigerian_banks():
    banks = cache.get('paystack_nigerian_nuban_banks_v1')
    if banks is not None:
        return banks
    banks = {}
    for item in list_banks():
        if not isinstance(item, dict):
            continue
        code = str(item.get('code', ''))
        name = item.get('name')
        if (not code.isascii() or not code.isdigit() or not isinstance(name, str)
                or not name.strip() or item.get('active') is False or item.get('is_deleted') is True
                or str(item.get('country', 'Nigeria')).lower() != 'nigeria'
                or item.get('currency', 'NGN') != 'NGN'
                or item.get('type', 'nuban') != 'nuban'):
            continue
        banks[code] = name.strip()
    if not banks:
        raise PaystackError('No Nigerian banks are available')
    result = [{'code': code, 'name': name} for code, name in sorted(banks.items(), key=lambda bank: bank[1].casefold())]
    cache.set('paystack_nigerian_nuban_banks_v1', result, 6 * 60 * 60)
    return result


def bank_for_code(code):
    return next((bank for bank in nigerian_banks() if bank['code'] == code), None)


def verified_account_name(account_number, bank_code):
    if not isinstance(account_number, str) or not re.fullmatch(r'[0-9]{10}', account_number):
        raise ValueError('Enter a 10-digit account number.')
    if not bank_for_code(bank_code):
        raise ValueError('Select a bank from the list.')
    return resolve_bank_account(account_number=account_number, bank_code=bank_code)


def bank_name_matches(member_name, account_name):
    def parts(value):
        return sorted(re.findall(r'[a-z0-9]+', value.casefold()))

    return bool(parts(member_name)) and parts(member_name) == parts(account_name)
