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
      "shares":find_col("承銷股數"),"initial_price":find_col("承銷價(元)"),
      "actual_price":find_col("實際承銷價(元)"),"listing":find_col("撥券日期"),"broker":find_col("主辦券商")}
    required = ("draw","name","code","market","start","end","shares","listing","broker")
    if any(indexes[key] is None for key in required):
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
        initial_price = number(get("initial_price")) if indexes["initial_price"] is not None else None
        actual_price = number(get("actual_price")) if indexes["actual_price"] is not None else None
        offer_price = actual_price if actual_price is not None else initial_price
        items.append({"draw_date":date_iso(get("draw")),"code":code,"name":clean(get("name")),
          "market":market,"subscribe_start":date_iso(get("start")),"subscribe_end":date_iso(get("end")),
          "shares":number(get("shares")),"offer_price":offer_price,"offer_price_initial":initial_price,
          "offer_price_actual":actual_price,"offer_price_type":"實際承銷價" if actual_price is not None else ("暫定承銷價" if initial_price is not None else None),
          "listing_date":date_iso(get("listing")),
          "underwriter":clean(get("broker")),"market_price":None,"quote_time":None,"quote_date":None,
          "quote_source":None,"quote_status":None,"spread":None,"premium":None,
          "business":None,"industry":None,"capital":None,"auditor":None,
          "dividends":[],"eps":[],"ownership":{"directors":None,"foreign":None,"other":None},
          "source_url":"https://www.twse.com.tw/zh/announcement/public.html"})
    return items

def roc_date(value):
    value = clean(value)
    if not value:
        return None
    digits = re.sub(r"\D", "", value)
    if len(digits) == 7 and digits[:3].isdigit():
        return f"{int(digits[:3]) + 1911:04d}-{digits[3:5]}-{digits[5:7]}"
    if len(digits) == 8 and digits[:4].isdigit():
        return f"{digits[:4]}-{digits[4:6]}-{digits[6:8]}"
    return date_iso(value)


def row_value(row, *keys):
    if not isinstance(row, dict):
        return None
    normalized = {str(key).strip(): value for key, value in row.items()}
    for key in keys:
        value = normalized.get(key)
        if clean(value) is not None:
            return value
    return None


def fetch_rows(url, label):
    try:
        response = requests.get(url, headers=HEADERS, timeout=45)
        response.raise_for_status()
        payload = response.json()
        if isinstance(payload, list):
            print(f"[quote] {label}: {len(payload)} rows")
            return payload
        print(f"[quote] {label}: unexpected response type")
    except Exception as error:
        print(f"[quote] {label} unavailable: {error}", file=sys.stderr)
    return []


def get_daily_quote_maps():
    maps = {"listed": {}, "otc": {}, "emerging": {}}
    listed_rows = fetch_rows("https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL", "TWSE listed daily close")
    for row in listed_rows:
        code = clean(row_value(row, "Code", "證券代號", "股票代號"))
        price = number(row_value(row, "ClosingPrice", "收盤價", "Close"))
        if code and price and price > 0:
            maps["listed"][code] = {
                "price": price, "date": roc_date(row_value(row, "Date", "日期")),
                "source": "證交所上市每日收盤行情", "status": "收盤價"
            }

    otc_rows = fetch_rows("https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes", "TPEx OTC daily close")
    for row in otc_rows:
        code = clean(row_value(row, "SecuritiesCompanyCode", "Code", "代號", "證券代號"))
        price = number(row_value(row, "Close", "ClosingPrice", "收盤價"))
        if code and price and price > 0:
            maps["otc"][code] = {
                "price": price, "date": roc_date(row_value(row, "Date", "資料日期")),
                "source": "櫃買中心上櫃每日收盤行情", "status": "收盤價"
            }

    esb_rows = fetch_rows("https://www.tpex.org.tw/openapi/v1/tpex_esb_latest_statistics", "TPEx emerging daily quote")
    for row in esb_rows:
        code = clean(row_value(row, "SecuritiesCompanyCode", "Code", "代號", "證券代號"))
        price = number(row_value(row, "TradePrice", "LastPrice", "LatestPrice", "成交", "成交價", "LastTradedPrice", "Close"))
        basis = "興櫃最後成交價"
        if not price or price <= 0:
            price = number(row_value(row, "AveragePrice", "Average", "日均價", "均價"))
            basis = "興櫃當日均價（無最後成交價）"
        if code and price and price > 0:
            date_value = row_value(row, "Date", "資料日期", "進度日期")
            time_value = row_value(row, "Time", "資料時間")
            maps["emerging"][code] = {
                "price": price, "date": roc_date(date_value),
                "time": clean(time_value), "source": "櫃買中心興櫃股票當日行情表",
                "status": basis
            }
    return maps


def load_previous_quotes():
    path = os.path.join("data", "data.json")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            old = json.load(handle)
        return {str(item.get("code")): item for item in old.get("items", []) if item.get("code")}
    except (OSError, json.JSONDecodeError, AttributeError):
        return {}


def update_item_quote(item, maps, previous):
    code = str(item.get("code") or "")
    market = str(item.get("market") or "")
    quote = None
    if market in ("初上市", "初上櫃", "第一上市", "第一上櫃"):
        quote = maps["emerging"].get(code)
    if quote is None:
        if "上櫃" in market:
            quote = maps["otc"].get(code)
        else:
            quote = maps["listed"].get(code)
    if quote is None:
        old = previous.get(code, {})
        old_price = number(old.get("market_price"))
        if old_price and old_price > 0:
            item["market_price"] = old_price
            item["quote_time"] = old.get("quote_time")
            item["quote_date"] = old.get("quote_date")
            item["quote_source"] = old.get("quote_source") or "前次已取得行情"
            item["quote_status"] = "沿用前次報價（本次未取得新報價）"
    else:
        item["market_price"] = quote["price"]
        item["quote_date"] = quote.get("date")
        item["quote_time"] = (quote.get("date") or "") + ((" " + quote["time"]) if quote.get("time") else "")
        item["quote_source"] = quote.get("source")
        item["quote_status"] = quote.get("status")
    price = item.get("market_price")
    offer = item.get("offer_price")
    if price is not None and offer is not None and offer > 0:
        item["spread"] = round(price - offer, 2)
        item["premium"] = round((price - offer) / offer * 100, 2)
    else:
        item["spread"], item["premium"] = None, None

def main():
    previous = load_previous_quotes()
    items = get_calendar()
    quote_maps = get_daily_quote_maps()
    for item in items:
        if item["offer_price"] is not None:
            update_item_quote(item, quote_maps, previous)
    try:
        items = enrich_items(items)
    except Exception as error:
        print(f"Fundamental data enrichment failed; preserving IPO calendar: {error}", file=sys.stderr)
    output = {"updated_at":datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S %Z"),
      "source":"公開申購承銷價：TWSE；上市收盤行情：TWSE OpenAPI；上櫃及興櫃行情：TPEx OpenAPI；主要經營業務及基本面：公開資訊觀測站／TWSE／TPEx","items":items}
    os.makedirs("data", exist_ok=True)
    temporary = "data/data.json.tmp"
    with open(temporary, "w", encoding="utf-8") as file: json.dump(output, file, ensure_ascii=False, indent=2)
    os.replace(temporary, "data/data.json")
    print(f"Updated {len(items)} records")

if __name__ == "__main__": main()
