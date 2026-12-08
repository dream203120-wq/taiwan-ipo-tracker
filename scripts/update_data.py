import json, os, re, sys, time
from datetime import datetime, timezone, timedelta
import requests
from ipo_fundamentals import enrich_items

TZ = timezone(timedelta(hours=8))
YEAR = datetime.now(TZ).year
URL = "https://www.twse.com.tw/rwd/zh/announcement/publicForm"
HEADERS = {"User-Agent": "Mozilla/5.0 TaiwanIPOTracker/1.0", "Accept": "application/json,*/*"}

def clean(value):
    if value is None: return None
    value = str(value).strip().replace(",", "").replace("元", "")
    return None if value in ("", "--", "-", "未訂出", "nan", "None") else value

def number(value):
    value = clean(value)
    try: return float(value) if value is not None else None
    except (TypeError, ValueError): return None

def date_iso(value):
    value = clean(value)
    if not value: return None
    match = re.match(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", value)
    if match:
        year = int(match.group(1))
        if year < 1911: year += 1911
        return f"{year:04d}-{int(match.group(2)):02d}-{int(match.group(3)):02d}"
    return value

def get_calendar():
    response = requests.get(URL, params={"response":"json", "yy":str(YEAR)}, headers=HEADERS, timeout=30)
    response.raise_for_status()
    payload = response.json()
    fields, rows = payload.get("fields") or [], payload.get("data") or []
    if not rows: raise RuntimeError("證交所公告回傳空資料，停止覆寫。")
    def find_col(*names):
        for name in names:
            for index, field in enumerate(fields):
                if name in str(field): return index
        return None
    indexes = {"draw":find_col("抽籤日期"),"name":find_col("證券名稱"),"code":find_col("證券代號"),
      "market":find_col("發行市場"),"start":find_col("申購開始日"),"end":find_col("申購結束日"),
      "shares":find_col("承銷股數"),"price":find_col("實際承銷價","承銷價(元)"),
      "listing":find_col("撥券日期"),"broker":find_col("主辦券商")}
    if any(value is None for value in indexes.values()):
        raise RuntimeError("證交所欄位格式與預期不同，停止更新。欄位："+repr(fields))
    items = []
    for row in rows:
        def get(key):
            index = indexes[key]
            return row[index] if index < len(row) else None
        code = clean(get("code"))
        if not code or not re.match(r"^[0-9A-Z]+$", code): continue
        market = clean(get("market")) or ""
        if "第一上市" in market: market = "第一上市"
        elif "第一上櫃" in market: market = "第一上櫃"
        elif "上櫃" in market: market = "初上櫃"
        elif "上市" in market: market = "初上市"
        if "公債" in market or "債券" in market: continue
        items.append({"draw_date":date_iso(get("draw")),"code":code,"name":clean(get("name")),
          "market":market,"subscribe_start":date_iso(get("start")),"subscribe_end":date_iso(get("end")),
          "shares":number(get("shares")),"offer_price":number(get("price")),"listing_date":date_iso(get("listing")),
          "underwriter":clean(get("broker")),"market_price":None,"quote_time":None,"spread":None,"premium":None,
          "business":None,"industry":None,"capital":None,"auditor":None,
          "dividends":[],"eps":[],"ownership":{"directors":None,"foreign":None,"other":None},
          "source_url":"https://www.twse.com.tw/zh/announcement/public.html"})
    return items

def get_quote(code):
    endpoint = "https://mis.twse.com.tw/stock/api/getStockInfo.jsp"
    try:
        response = requests.get(endpoint, params={"ex_ch":f"tse_{code}.tw|otc_{code}.tw","json":"1","delay":"0"}, headers=HEADERS, timeout=12)
        response.raise_for_status()
        for item in response.json().get("msgArray", []):
            price = number(item.get("z")) or number(item.get("y"))
            if price and price > 0: return price, item.get("t") or item.get("d")
    except Exception as error:
        print(f"quote {code}: {error}", file=sys.stderr)
    return None, None

def main():
    items = get_calendar()
    for item in items:
        if item["offer_price"] is not None:
            price, quote_time = get_quote(item["code"])
            item["market_price"], item["quote_time"] = price, quote_time
            if price is not None:
                item["spread"] = round(price-item["offer_price"], 2)
                item["premium"] = round((price-item["offer_price"])/item["offer_price"]*100, 2) if item["offer_price"] else None
            time.sleep(0.15)
    try:
        items = enrich_items(items)
    except Exception as error:
        print(f"Fundamental data enrichment failed; preserving IPO calendar: {error}", file=sys.stderr)
    output = {"updated_at":datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S %Z"),
      "source":"TWSE/TPEx 公開申購與行情資料；主要經營業務：MOPS 公司基本資料；年度 EPS：MOPS 年度財報；歷年股利：TWSE/TPEx OpenAPI 與 FinMind","items":items}
    os.makedirs("data", exist_ok=True)
    temporary = "data/data.json.tmp"
    with open(temporary, "w", encoding="utf-8") as file: json.dump(output, file, ensure_ascii=False, indent=2)
    os.replace(temporary, "data/data.json")
    print(f"Updated {len(items)} records")

if __name__ == "__main__": main()
