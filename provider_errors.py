"""Conservative billing classification; auth/rate/model errors are not billing."""
import re


def is_billing_error(error: BaseException) -> bool:
    seen = set()
    current = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        status = getattr(current, 'status_code', 0)
        text = str(current).lower()
        if status == 402 or re.search(r'\b(?:http|error code:)\s*402\b', text):
            return True
        if any(marker in text for marker in (
            'insufficient balance', 'insufficient_balance', 'insufficient_quota',
            'arrearage', 'account overdue', '余额不足', '账户欠费', '账号欠费',
        )):
            return True
        current = current.__cause__ or current.__context__
    return False


BILLING_MESSAGE = 'API 欠费／余额或付费额度不足，任务已暂停。请给报错服务商账户充值后点击“充值后继续”；已保存的生成结果不会重复处理。'
