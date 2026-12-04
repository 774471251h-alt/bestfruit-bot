[app.py](https://github.com/user-attachments/files/35889240/app.py)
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
    r = requests.post(url, headers={"X-API-Key": KAPSO_KEY}, json={
        "messaging_product": "whatsapp",
        "to": to,
        "type": "text",
        "text": {"body": text},
    }, timeout=15)
    print("SEND to=%s status=%s %s" % (to, r.status_code, r.text[:300]), flush=True)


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


BUSINESS_PHONE = os.environ.get("BUSINESS_PHONE", "966563526152")
SEEN = set()


def find_messages(o, out):
    """يبحث في أي شكل JSON عن رسائل نصية واردة."""
    if isinstance(o, dict):
        sender = o.get("from")
        t = o.get("text")
        body = t.get("body") if isinstance(t, dict) else (t if isinstance(t, str) else None)
        if isinstance(sender, str) and body:
            out.append({"id": o.get("id") or o.get("message_id"),
                        "from": sender, "text": body,
                        "direction": o.get("direction")})
        else:
            for v in o.values():
                find_messages(v, out)
    elif isinstance(o, list):
        for v in o:
            find_messages(v, out)


@app.route("/webhook", methods=["POST"])
def webhook():
    data = request.get_json(silent=True) or {}
    event = request.headers.get("X-Webhook-Event", "")
    print("WEBHOOK event=%s body=%s" % (event, json.dumps(data, ensure_ascii=False)[:600]), flush=True)

    if event and event != "whatsapp.message.received":
        return jsonify(ok=True)

    msgs = []
    find_messages(data, msgs)
    for m in msgs:
        customer = "".join(c for c in m["from"] if c.isdigit())
        if customer == BUSINESS_PHONE or m.get("direction") == "outbound":
            continue
        if m["id"]:
            if m["id"] in SEEN:
                continue
            SEEN.add(m["id"])
        try:
            reply = answer(customer, m["text"])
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
        except Exception as e:
            print("ERROR:", repr(e), flush=True)
    return jsonify(ok=True)


@app.route("/")
def home():
    return "ok"
