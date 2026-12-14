"""텔레그램 알림 (토큰이 없으면 콘솔 출력만)."""
from __future__ import annotations

from .config import CFG


def send(text: str) -> bool:
    if not (CFG.telegram_token and CFG.telegram_chat):
        print("[텔레그램 미설정]\n" + text)
        return False
    import requests
    try:
        r = requests.post(f"https://api.telegram.org/bot{CFG.telegram_token}/sendMessage", timeout=15,
                          data={"chat_id": CFG.telegram_chat, "text": text[:4000], "disable_web_page_preview": True})
        return r.ok
    except Exception as e:
        print("텔레그램 실패:", e)
        return False
