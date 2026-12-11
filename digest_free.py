"""Bepul variant: GitHub Actions (cron) + Gemini API (bepul tarif) + Telegram.
Postlar faqat OWNER_ID ga yuboriladi. Kanalga o'zingiz forward qilasiz.
"""
import datetime as dt
import html
import json
import os
import re
import sys
import time

import httpx

_missing = [k for k in ("GEMINI_API_KEY", "TELEGRAM_BOT_TOKEN", "OWNER_ID")
            if not os.environ.get(k)]
if _missing:
    sys.exit("Secret topilmadi yoki bo'sh: " + ", ".join(_missing)
             + " (Settings > Secrets and variables > Actions)")

GEMINI_KEY = os.environ["GEMINI_API_KEY"]
MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
TG_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
OWNER_ID = os.environ["OWNER_ID"]
WINDOW_HOURS = 48
GEM = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"


def gemini(prompt: str, search: bool):
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2}}
    if search:
        body["tools"] = [{"google_search": {}}]
    for attempt in range(3):
        r = httpx.post(GEM, json=body, timeout=120,
                       headers={"x-goog-api-key": GEMINI_KEY})
        if r.status_code == 429 and attempt < 2:
            time.sleep(30)
            continue
        r.raise_for_status()
        return r.json()["candidates"][0]


def cand_text(c) -> str:
    return "".join(p.get("text", "") for p in c["content"]["parts"])


def extract_json(text: str):
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        raise ValueError("JSON topilmadi")
    return json.loads(m.group(0))


def tg(text: str):
    r = httpx.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                   json={"chat_id": OWNER_ID, "text": text,
                         "parse_mode": "HTML",
                         "disable_web_page_preview": True}, timeout=30)
    r.raise_for_status()


def page_text(client: httpx.Client, url: str):
    """Sahifani ochadi, (yakuniy_url, matn) qaytaradi; ochilmasa None."""
    try:
        r = client.get(url, follow_redirects=True, timeout=20)
        if r.status_code >= 400:
            return None
        t = re.sub(r"<(script|style).*?</\1>", " ", r.text, flags=re.S | re.I)
        t = html.unescape(re.sub(r"<[^>]+>", " ", t))
        return str(r.url), t
    except Exception:
        return None


def nums(s: str) -> set[str]:
    return {n.replace(",", "") for n in re.findall(r"\d+(?:[.,]\d+)?", s)}


def main():
    now = dt.datetime.now(dt.timezone.utc)
    prompt = f"""Hozir {now:%Y-%m-%d %H:%M} UTC. Marketing va sotuv (e-commerce, reklama,
ad-tech, B2B sales, AI marketing) bo'yicha SO'NGGI {WINDOW_HOURS} SOAT ichidagi eng muhim
yangiliklarni internetdan top. Faqat ishonchli manbalar, iloji bo'lsa kompaniyaning o'z e'loni.
Faqat JSON massiv qaytar (10 tagacha, eng muhimi birinchi):
[{{"title":"...","published":"YYYY-MM-DD","url":"to'liq havola",
"facts":["manbada aniq yozilgan fakt"],"caveats":"cheklov yoki bo'sh"}}]
Manbada yo'q raqam yozma. Sanasi noaniq yoki eski yangilikni qo'shma."""
    cands = extract_json(cand_text(gemini(prompt, search=True)))

    cutoff = (now - dt.timedelta(hours=WINDOW_HOURS)).date()
    verified = []
    with httpx.Client(headers={"User-Agent": "Mozilla/5.0"}) as http:
        for c in cands:
            try:
                pub = dt.date.fromisoformat(c["published"][:10])
            except Exception:
                continue
            if pub < cutoff or not c.get("facts"):
                continue
            res = page_text(http, c.get("url", ""))
            if not res:
                print("Rad (havola ochilmadi):", c.get("url"))
                continue
            final_url, text = res
            page_nums = nums(text)
            fact_nums = nums(" ".join(c["facts"]))
            if not fact_nums <= page_nums:
                print("Rad (raqam sahifada topilmadi):", c["title"])
                continue
            c["url"] = final_url
            verified.append(c)
    verified = verified[:10]

    if not verified:
        tg(f"Bugun tasdiqlangan yangilik topilmadi (nomzod: {len(cands)}).")
        return

    wprompt = f"""Quyidagi TASDIQLANGAN yangiliklardan o'zbek (lotin) Telegram postlar yoz.
Qoidalar: faqat "facts" dagi ma'lumot; yangi raqam/nom/sana qo'shma; "caveats" bo'lsa
⚠️ bilan qisqa ayt. Format: emoji + <b>sarlavha</b>, 2-4 qisqa gap, "💡 Xulosa:" qatori,
2-3 hashtag. Faqat <b>,<i> teglari. Havola qo'shma. Har post <=700 belgi.
Faqat JSON: [{{"i":0,"post":"..."}}]
{json.dumps(verified, ensure_ascii=False)}"""
    posts = extract_json(cand_text(gemini(wprompt, search=False)))

    tg(f"✅ {len(verified)} ta tasdiqlangan yangilik ({len(cands)} nomzoddan). "
       "Hech biri chop etilmagan. Yoqqanini kanalga o'zingiz forward qiling.")
    sent = 0
    for p in posts:
        i = p.get("i")
        if not isinstance(i, int) or not 0 <= i < len(verified):
            continue
        body = re.sub(r"<[^>]+>", "", p["post"])
        src = nums(json.dumps(verified[i], ensure_ascii=False))
        if not nums(body) <= src:
            print("Rad (post raqami manbada yo'q):", verified[i]["title"])
            continue
        tg(f'{p["post"]}\n\n📎 <a href="{verified[i]["url"]}">Manba</a>')
        sent += 1
        time.sleep(1)
    print("Yuborildi:", sent)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print("Xatolik:", repr(e), file=sys.stderr)
        try:
            tg(f"❌ Xatolik: {e}")
        finally:
            sys.exit(1)
