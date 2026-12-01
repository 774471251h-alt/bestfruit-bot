import os, csv, io, json, time
import requests
from flask import Flask, request, jsonify
import anthropic

app = Flask(__name__)
client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

KAPSO_KEY = os.environ["KAPSO_API_KEY"]
PHONE_ID = os.environ["PHONE_NUMBER_ID"]
SHEET_URL = os.environ["SHEET_CSV_URL"]
OWNER = os.environ["OWNER_PHONE"]
MODEL = os.environ.get("MODEL", "claude-sonnet-5-5")

HISTORY = {}
_cache = {"t": 0, "text": ""}


def get_prices():
    if time.time() - _cache["t"] < 120 and _cache["text"]:
        return _cache["text"]
    r = requests.get(SHEET_URL, timeout=15)
    r.encoding = "utf-8"
    rows = list(csv.DictReader(io.StringIO(r.text)))
    lines = []
    for row in rows:
        if row.get("متوفر", "").strip() != "نعم":
            continue
        lines.append("%s | %s | %s ريال لكل %s" % (
            row.get("الفئة", ""), row.get("الصنف", ""),
            row.get("السعر (ريال)", ""), row.get("الوحدة", "")))
    _cache["t"] = time.time()
    _cache["text"] = "\n".join(lines)
    return _cache["text"]


SYSTEM = """أنت مساعد محل خضار وفواكه في حي النهضة بجدة.
ترد بالعربية باللهجة السعودية البسيطة، بأدب واختصار.
أجب عن الأسعار من قائمة اليوم فقط، ولا تخترع سعراً ولا صنفاً.
إذا الصنف غير موجود أو غير متوفر، اعتذر واقترح بديلاً من القائمة.
عند الطلب اسأل عن: الأصناف والكميات، ثم الحي والعنوان.
رسوم التوصيل: 3 ريال داخل حي النهضة، و20 ريال لباقي أحياء جدة.
احسب المجموع (الأصناف + التوصيل) وأعد على الزبون ملخص الطلب واطلب تأكيده.
بعد ما يؤكد الزبون اكتب في آخر ردك سطراً واحداً بهذا الشكل بالضبط:
ORDER_CONFIRMED: {"items": "...", "total": 0, "address": "..."}
ولا تكتب هذا السطر قبل التأكيد الصريح.
إذا سأل عن شي خارج المحل أو غير واضح، قل له إن صاحب المحل بيتواصل معه.

قائمة اليوم:
{prices}
"""


def send_whatsapp(to, text):
    url = "https://api.kapso.ai/meta/whatsapp/v24.0/%s/messages" % PHONE_ID
    requests.post(url, headers={"X-API-Key": KAPSO_KEY}, json={
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text},
    }, timeout=15)


def answer(customer, text):
    hist = HISTORY.setdefault(customer, [])
    hist.append({"role": "user", "content": text})
    del hist[:-20]
    resp = client.messages.create(
        model=MODEL, max_tokens=700,
        system=SYSTEM.replace("{prices}", get_prices()),
        messages=hist)
    reply = resp.content[0].text
    hist.append({"role": "assistant", "content": reply})
    return reply


@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}
    try:
        msg = data["message"]
        customer = msg["from"]
        text = msg["text"]["body"]
    except (KeyError, TypeError):
        return jsonify(ok=True)

    reply = answer(customer, text)

    if "ORDER_CONFIRMED:" in reply:
        head, _, tail = reply.partition("ORDER_CONFIRMED:")
        reply = head.strip() or "تم تأكيد طلبك، وبنتواصل معك قريباً."
        try:
            order = json.loads(tail.strip())
            note = "طلب جديد من %s\nالأصناف: %s\nالمجموع: %s ريال\nالعنوان: %s" % (
                customer, order.get("items"), order.get("total"), order.get("address"))
        except Exception:
            note = "طلب جديد من %s\n%s" % (customer, tail.strip())
        send_whatsapp(OWNER, note)

    send_whatsapp(customer, reply)
    return jsonify(ok=True)


@app.route("/")
def home():
    return "ok"
