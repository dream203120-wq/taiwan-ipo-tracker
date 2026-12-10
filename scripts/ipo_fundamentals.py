import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
from html.parser import HTMLParser

import requests

TZ = timezone(timedelta(hours=8))
CACHE_PATH = os.path.join("data", "ipo_fundamentals_history.json")
TWSE = "https://openapi.twse.com.tw/v1"
TPEX = "https://www.tpex.org.tw/openapi/v1"
MOPS_FIN = "https://mopsov.twse.com.tw/mops/web/ajax_t163sb04"
MOPS_COMPANY = "https://mops.twse.com.tw/mops/web/ajax_t05st03"
MOPS_DIV = "https://mops.twse.com.tw/server-java/t05st09sub"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"

INDUSTRIES = {
    "01":"水泥工業","02":"食品工業","03":"塑膠工業","04":"紡織纖維","05":"電機機械",
    "06":"電器電纜","08":"玻璃陶瓷","09":"造紙工業","10":"鋼鐵工業","11":"橡膠工業",
    "12":"汽車工業","14":"建材營造","15":"航運業","16":"觀光餐旅","17":"金融保險",
    "18":"貿易百貨","19":"綜合","20":"其他","21":"化學工業","22":"生技醫療",
    "23":"油電燃氣","24":"半導體業","25":"電腦及週邊設備","26":"光電業",
    "27":"通信網路業","28":"電子零組件業","29":"電子通路業","30":"資訊服務業",
    "31":"其他電子業","32":"文化創意業","33":"農業科技業","34":"電子商務",
    "35":"綠能環保","36":"數位雲端","37":"運動休閒","38":"居家生活"
}

class Tables(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables = []
        self.table = None
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag == "table":
            self.table = []
        elif tag == "tr" and self.table is not None:
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []
        elif tag == "br" and self.cell is not None:
            self.cell.append(" ")

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_entityref(self, name):
        if self.cell is not None:
            self.cell.append(" ")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("td", "th") and self.cell is not None:
            self.row.append(normalize_text("".join(self.cell)))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.table is not None:
                self.table.append(self.row)
            self.row = None
        elif tag == "table" and self.table is not None:
            if self.table:
                self.tables.append(self.table)
            self.table = None

def normalize_text(value):
    return re.sub(r"\s+", " ", str(value or "").replace("\xa0", " ")).strip()

def number(value):
    text = normalize_text(value).replace(",", "").replace("元", "").replace("%", "")
    if text in ("", "--", "-", "－", "N/A", "nan", "None"):
        return None
    try:
        result = float(text)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None

def code_text(value):
    text = normalize_text(value).upper()
    return text if re.fullmatch(r"[0-9A-Z]{3,8}", text) else None

def first_value(row, names):
    for name in names:
        value = row.get(name)
        if value is not None and normalize_text(value) not in ("", "--", "-", "－"):
            return value
    return None

def json_rows(payload):
    if isinstance(payload, list):
        return [r for r in payload if isinstance(r, dict)]
    if isinstance(payload, dict):
        for key in ("data", "items", "result", "aaData"):
            value = payload.get(key)
            if isinstance(value, list):
                if value and isinstance(value[0], dict):
                    return value
                fields = payload.get("fields")
                if isinstance(fields, list):
                    return [dict(zip(fields, row)) for row in value if isinstance(row, (list, tuple))]
        tables = payload.get("tables")
        if isinstance(tables, list):
            for table in tables:
                if not isinstance(table, dict):
                    continue
                value = table.get("data") or table.get("rows")
                fields = table.get("fields") or table.get("columns") or payload.get("fields")
                if isinstance(fields, list) and fields and isinstance(fields[0], dict):
                    fields = [first_value(field, ["name", "title", "field", "label"]) for field in fields]
                if isinstance(value, list) and isinstance(fields, list):
                    return [dict(zip(fields, row)) for row in value if isinstance(row, (list, tuple))]
                if isinstance(value, list) and value and isinstance(value[0], dict):
                    return value
        return []
    return []

def fetch_json(session, url, params=None):
    response = session.get(url, params=params, timeout=35)
    response.raise_for_status()
    payload = response.json()
    rows = json_rows(payload)
    if not rows:
        raise RuntimeError(f"JSON endpoint returned no rows: {url}")
    return rows

def cache_read():
    try:
        with open(CACHE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            data.setdefault("profiles", {})
            data.setdefault("eps", {})
            data.setdefault("dividends", {})
            data.setdefault("processed", {})
            return data
    except (OSError, ValueError):
        pass
    return {"updated_at": None, "profiles": {}, "eps": {}, "dividends": {}, "processed": {}}

def cache_write(cache):
    os.makedirs("data", exist_ok=True)
    cache["updated_at"] = datetime.now(TZ).strftime("%Y-%m-%d %H:%M:%S UTC+08:00")
    temp = CACHE_PATH + ".tmp"
    with open(temp, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    os.replace(temp, CACHE_PATH)

def recent_attempt(processed, key, days=7):
    info = processed.get(key) or {}
    when = info.get("attempted_at")
    if not when:
        return False
    try:
        at = datetime.fromisoformat(when)
        return datetime.now(TZ) - at < timedelta(days=days)
    except ValueError:
        return False

def profile_records(session):
    sources = [
        ("TWSE 上市公司基本資料", f"{TWSE}/opendata/t187ap03_L"),
        ("TWSE 公開發行公司基本資料", f"{TWSE}/opendata/t187ap03_P"),
        ("TPEx 上櫃公司基本資料", f"{TPEX}/mopsfin_t187ap03_O"),
        ("TPEx 興櫃公司基本資料", f"{TPEX}/mopsfin_t187ap03_R"),
    ]
    merged = {}
    for source, url in sources:
        try:
            rows = fetch_json(session, url)
        except Exception as exc:
            print(f"[fundamentals] profile source unavailable ({source}): {exc}")
            continue
        print(f"[fundamentals] profile source {source}: {len(rows)} rows")
        for row in rows:
            code = code_text(first_value(row, ["公司代號", "證券代號", "股票代號", "Code", "SecuritiesCompanyCode"]))
            if not code:
                continue
            industry_code = normalize_text(first_value(row, ["產業別", "產業類別", "Industry", "SecuritiesIndustryCode"]))
            industry = INDUSTRIES.get(industry_code)
            if industry is None and industry_code and industry_code.isdigit():
                industry = f"產業代碼 {industry_code}"
            capital = number(first_value(row, ["實收資本額", "實收資本額(元)", "實收資本額（元）", "Paidin.Capital.NTDollars", "PaidinCapital"]))
            shares = number(first_value(row, ["已發行普通股數或TDR原股發行股數", "已發行普通股數", "普通股發行股數", "發行股數", "IssueShares"]))
            business = first_value(row, ["主要營業項目", "營業項目", "主要商品及服務", "主要產品", "所營事業"])
            candidate = {
                "name": first_value(row, ["公司名稱", "公司簡稱", "證券名稱", "股票名稱"]),
                "industry": industry,
                "industry_code": industry_code or None,
                "capital": capital,
                "shares_outstanding": shares,
                "auditor": first_value(row, ["簽證會計師事務所", "會計師事務所", "AccountingFirm"]),
                "website": first_value(row, ["網址", "公司網址", "WebAddress", "Website"]),
                "business": business,
                "profile_date": first_value(row, ["出表日期", "資料日期", "資料年月", "Date"]),
                "profile_source": source
            }
            previous = merged.get(code, {})
            # Preserve a useful field from earlier sources when the later source is blank.
            merged[code] = {k: (v if v not in (None, "") else previous.get(k)) for k, v in candidate.items()}
    return merged


def parse_mops_business(html_text):
    """Extract the self-reported primary business field from MOPS company profile HTML."""
    labels = ("主要經營業務", "主要營業項目", "公司經營業務")
    # MOPS markup varies by company and may contain nested tables. Parse every
    # table row independently rather than relying on the older nested-table parser.
    class BusinessRows(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.rows, self.row, self.cell = [], None, None
        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag == "tr":
                self.row = []
            elif tag in ("td", "th") and self.row is not None:
                self.cell = []
            elif tag == "br" and self.cell is not None:
                self.cell.append(" ")
        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)
        def handle_endtag(self, tag):
            tag = tag.lower()
            if tag in ("td", "th") and self.cell is not None and self.row is not None:
                self.row.append(normalize_text("".join(self.cell)))
                self.cell = None
            elif tag == "tr" and self.row is not None:
                if self.row:
                    self.rows.append(self.row)
                self.row = None

    parser = BusinessRows()
    parser.feed(html_text or "")
    for row in parser.rows:
        for index, cell in enumerate(row):
            key = normalize_text(cell).replace(" ", "").replace("：", ":")
            if not any(label in key for label in labels):
                continue
            values = []
            for value in row[index + 1:]:
                text = normalize_text(value)
                compact = text.replace(" ", "").replace("：", ":")
                if not text:
                    continue
                if any(label in compact for label in labels):
                    break
                if compact in ("資料來源", "公司提供", "公司資料"):
                    continue
                values.append(text)
            business = normalize_text(" ".join(values))
            if business and business not in ("-", "--", "無"):
                return business

    # Fallback for MOPS versions that render the label/value pair outside a
    # conventional table row. Strip markup and inspect the text following label.
    plain = normalize_text(re.sub(r"<[^>]*>", " ", html_text or ""))
    for label in labels:
        match = re.search(re.escape(label) + r"\s*[:：]?\s*(.{3,500}?)(?=(?:公司地址|公司電話|董事長|總經理|資料來源|公司基本資料)|$)", plain)
        if match:
            business = normalize_text(match.group(1))
            if business and business not in ("-", "--", "無"):
                return business
    return None


def decode_mops_html(response):
    raw = response.content
    decoded = raw.decode("utf-8", errors="replace")
    if decoded.count("\ufffd") > 5 or "主要經營業務" not in decoded:
        for encoding in ("cp950", "big5"):
            candidate = raw.decode(encoding, errors="replace")
            if candidate.count("\ufffd") < decoded.count("\ufffd"):
                decoded = candidate
            if "主要經營業務" in candidate:
                decoded = candidate
                break
    return decoded


def fetch_mops_business(session, items, cache, max_requests=220):
    """Fetch official MOPS company-profile business text for IPO calendar symbols."""
    processed = cache.setdefault("processed", {})
    profiles = cache.setdefault("profiles", {})
    codes = []
    seen = set()
    for item in sorted(items, key=lambda x: str(x.get("draw_date") or ""), reverse=True):
        code = code_text(item.get("code"))
        if code and code not in seen:
            seen.add(code)
            codes.append(code)

    requests_used = 0
    obtained = 0
    empty = 0
    errors = 0
    consecutive_errors = 0
    for index, code in enumerate(codes):
        key = f"mops_business:{code}"
        state = processed.get(key) or {}
        if state.get("status") == "ok" and profiles.get(code, {}).get("business"):
            continue
        # Recheck legacy empty results once after the MOPS parser/source update.
        if state.get("parser_version") == 4 and state.get("status") in ("empty", "retry") and recent_attempt(processed, key, days=7):
            continue
        if requests_used >= max_requests:
            cache_write(cache)
            print(f"[fundamentals] MOPS business request budget reached ({requests_used}/{max_requests}); remaining symbols continue next schedule")
            break

        form = {
            "encodeURIComponent": "1",
            "step": "1",
            "firstin": "1",
            "off": "1",
            "keyword4": "",
            "code1": "",
            "TYPEK2": "",
            "checkbtn": "",
            "queryName": "co_id",
            "inpuType": "co_id",
            "TYPEK": "all",
            "co_id": code
        }
        try:
            response = session.post(
                MOPS_COMPANY,
                data=form,
                timeout=30,
                headers={
                    "User-Agent": USER_AGENT,
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Referer": "https://mops.twse.com.tw/mops/web/t05st03",
                    "Origin": "https://mops.twse.com.tw",
                    "Accept": "text/html,*/*"
                }
            )
            response.raise_for_status()
            html = decode_mops_html(response)
            if len(html) < 500 or "FOR SECURITY REASONS" in html or "安全性考量" in html:
                raise RuntimeError("MOPS 公司基本資料回應為安全檢查頁或空白頁")
            business = parse_mops_business(html)
            now = datetime.now(TZ).isoformat(timespec="seconds")
            if business:
                profile = profiles.setdefault(code, {})
                profile["business"] = business
                profile["business_source"] = "公開資訊觀測站（公司基本資料／主要經營業務）"
                profile["business_source_url"] = "https://mops.twse.com.tw/mops/web/t05st03"
                profile["business_source_type"] = "MOPS_company_profile"
                profile["business_retrieved_at"] = now
                processed[key] = {
                    "status": "ok",
                    "parser_version": 4,
                    "attempted_at": now,
                    "chars": len(business)
                }
                obtained += 1
                consecutive_errors = 0
            else:
                processed[key] = {
                    "status": "empty",
                    "parser_version": 4,
                    "attempted_at": now,
                    "reason": "公司基本資料頁未找到主要經營業務欄位"
                }
                empty += 1
                consecutive_errors = 0
        except Exception as exc:
            errors += 1
            consecutive_errors += 1
            attempted_at = datetime.now(TZ).isoformat(timespec="seconds")
            processed[key] = {
                "status": "retry",
                "parser_version": 4,
                "attempted_at": attempted_at,
                "error": str(exc)[:240]
            }
            print(f"[fundamentals] MOPS business unavailable {code}: {exc}")
            if consecutive_errors >= 3:
                for pending_code in codes[index + 1:]:
                    pending_key = f"mops_business:{pending_code}"
                    pending_state = processed.get(pending_key) or {}
                    if pending_state.get("status") == "ok" and profiles.get(pending_code, {}).get("business"):
                        continue
                    processed[pending_key] = {
                        "status": "retry",
                        "parser_version": 4,
                        "attempted_at": attempted_at,
                        "error": "MOPS 連續 3 次連線失敗，暫停本輪剩餘查詢；7 天後再試"
                    }
                print(f"[fundamentals] MOPS business circuit breaker: stopped after 3 consecutive errors; deferred {len(codes) - index - 1} symbols")
                break

        requests_used += 1
        if requests_used % 10 == 0:
            cache_write(cache)
            print(f"[fundamentals] MOPS business progress: {requests_used}/{min(len(codes), max_requests)} requests, obtained={obtained}, empty={empty}, errors={errors}")
        time.sleep(0.45)

    cache_write(cache)
    print(f"[fundamentals] MOPS business complete: requests={requests_used}, obtained={obtained}, empty={empty}, errors={errors}, symbols={len(codes)}")

def fetch_eps_openapi(session, cache):
    sources = [
        ("TWSE 上市公司 EPS", f"{TWSE}/opendata/t187ap14_L"),
        ("TPEx 上櫃公司 EPS", f"{TPEX}/mopsfin_t187ap14_O"),
    ]
    eps_cache = cache.setdefault("eps", {})
    for source, url in sources:
        try:
            rows = fetch_json(session, url)
        except Exception as exc:
            print(f"[fundamentals] EPS source unavailable ({source}): {exc}")
            continue
        periods = set()
        count = 0
        for row in rows:
            code = code_text(first_value(row, ["公司代號", "證券代號", "股票代號", "SecuritiesCompanyCode"]))
            raw_year = number(first_value(row, ["年度", "財報年度", "year"]))
            raw_quarter = number(first_value(row, ["季別", "季度", "season"]))
            eps_value = number(first_value(row, ["基本每股盈餘(元)", "基本每股盈餘（元）", "基本每股盈餘", "EPS"]))
            if not code or raw_year is None or eps_value is None:
                continue
            year = int(raw_year)
            if year < 300:
                year += 1911
            # Only Q4 is the full-year cumulative EPS figure; never chart Q1-Q3 as annual EPS.
            if raw_quarter is None or int(raw_quarter) != 4:
                continue
            record = {
                "year": year, "value": eps_value,
                "name": first_value(row, ["公司名稱", "公司簡稱", "證券名稱"]),
                "source": source,
                "report_quarter": 4 if raw_quarter is not None else None,
                "report_date": first_value(row, ["出表日期", "資料日期"])
            }
            eps_cache.setdefault(code, {})[str(year)] = record
            periods.add((year, int(raw_quarter) if raw_quarter is not None else 0))
            count += 1
        print(f"[fundamentals] EPS source {source}: rows={len(rows)} annual_records={count} periods={sorted(periods)}")
    cache_write(cache)


def parse_mops_eps(html_text, year):
    parser = Tables()
    parser.feed(html_text)
    found = {}
    for table in parser.tables:
        for pos, header in enumerate(table):
            if not any("公司代號" in h for h in header):
                continue
            code_i = next(i for i, h in enumerate(header) if "公司代號" in h)
            name_i = next((i for i, h in enumerate(header) if "公司名稱" in h), None)
            eps_i = next((i for i, h in enumerate(header) if "基本每股盈餘" in h or h.strip() == "每股盈餘"), None)
            if eps_i is None:
                continue
            for row in table[pos + 1:]:
                if max(code_i, eps_i, name_i or 0) >= len(row):
                    continue
                code = code_text(row[code_i])
                eps = number(row[eps_i])
                if not code or eps is None:
                    continue
                name = row[name_i] if name_i is not None else None
                found[code] = {"year": int(year), "value": eps, "name": name, "source": "MOPS 年度第4季綜合損益表"}
            break
    return found

def fetch_annual_eps(session, cache):
    """Backfill all companies' annual EPS with one MOPS Q4 summary request per market/year."""
    end_year = datetime.now(TZ).year - 1
    start_year = 2013
    processed = cache.setdefault("processed", {})
    eps_cache = cache.setdefault("mops_eps", {})
    consecutive_errors = 0
    requests_used = 0

    for year in range(end_year, start_year - 1, -1):
        roc_year = year - 1911
        for typek in ("sii", "otc", "rotc"):
            key = f"mops_eps_summary:{year}:{typek}"
            state = processed.get(key) or {}
            if state.get("status") in ("ok", "empty"):
                continue
            if recent_attempt(processed, key, days=14):
                continue

            form = {
                "encodeURIComponent": "1", "step": "1", "firstin": "1", "off": "1",
                "isQuery": "Y", "TYPEK": typek, "year": str(roc_year), "season": "04"
            }
            try:
                response = session.post(
                    MOPS_FIN, data=form, timeout=40,
                    headers={
                        "Content-Type": "application/x-www-form-urlencoded",
                        "User-Agent": USER_AGENT,
                        "Referer": "https://mopsov.twse.com.tw/",
                        "Accept": "text/html,*/*",
                        "Accept-Encoding": "gzip"
                    }
                )
                response.raise_for_status()
                html = response.content.decode("utf-8", errors="replace")
                if "FOR SECURITY REASONS" in html or "安全性考量" in html or len(html) < 1000:
                    raise RuntimeError("MOPS 年度彙總回應為安全檢查頁或空白頁")
                values = parse_mops_eps(html, year)
                if not values:
                    processed[key] = {
                        "status": "empty", "rows": 0,
                        "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                    }
                    print(f"[fundamentals] annual EPS summary {year} {typek}: no matching annual EPS rows")
                else:
                    for code, record in values.items():
                        eps_cache.setdefault(code, {})[str(year)] = record
                    processed[key] = {
                        "status": "ok", "rows": len(values),
                        "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                    }
                    print(f"[fundamentals] annual EPS summary {year} {typek}: {len(values)} companies")
                consecutive_errors = 0
            except Exception as exc:
                consecutive_errors += 1
                processed[key] = {
                    "status": "retry", "error": str(exc)[:240],
                    "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                }
                print(f"[fundamentals] annual EPS summary unavailable {year} {typek}: {exc}")
                if consecutive_errors >= 3:
                    cache_write(cache)
                    print("[fundamentals] annual EPS summary halted after 3 consecutive upstream errors; retry next schedule")
                    return
            requests_used += 1
            if requests_used % 10 == 0:
                cache_write(cache)
            time.sleep(0.8)

    cache_write(cache)
    print(f"[fundamentals] annual EPS summary complete: requests={requests_used}, symbols={len(eps_cache)}")


def parse_mops_dividend(html_text, default_year):
    parser = Tables()
    parser.feed(html_text)
    found = {}
    for table in parser.tables:
        for pos, header in enumerate(table):
            code_i = next((i for i, h in enumerate(header) if ("公司代號" in h or "股票代號" in h or "證券代號" in h)), None)
            if code_i is None:
                continue
            cash_i = next((i for i, h in enumerate(header) if "現金股利" in h and "總金額" not in h and "總額" not in h), None)
            stock_is = [i for i, h in enumerate(header) if ("盈餘配股" in h or "公積配股" in h or "股票股利" in h) and "總股數" not in h]
            if cash_i is None and not stock_is:
                continue
            year_i = next((i for i, h in enumerate(header) if "年度" in h), None)
            name_i = next((i for i, h in enumerate(header) if "公司名稱" in h or "股票名稱" in h), None)
            for row in table[pos + 1:]:
                if code_i >= len(row):
                    continue
                code = code_text(row[code_i])
                if not code:
                    continue
                year = default_year
                if year_i is not None and year_i < len(row):
                    parsed_year = number(row[year_i])
                    if parsed_year and 1900 < parsed_year < 3000:
                        year = int(parsed_year)
                    elif parsed_year and parsed_year < 300:
                        year = int(parsed_year) + 1911
                cash = number(row[cash_i]) if cash_i is not None and cash_i < len(row) else 0.0
                stock_values = [number(row[i]) for i in stock_is if i < len(row)]
                stock = sum(v for v in stock_values if v is not None) if stock_values else 0.0
                if cash is None and all(v is None for v in stock_values):
                    continue
                item = found.setdefault(code, {}).setdefault(str(year), {
                    "year": int(year), "cash": 0.0, "stock": 0.0, "total": 0.0,
                    "name": row[name_i] if name_i is not None and name_i < len(row) else None,
                    "source": "MOPS 股利分派年度彙總"
                })
                item["cash"] += cash or 0.0
                item["stock"] += stock
                item["total"] = item["cash"] + item["stock"]
            break
    return found

def fetch_annual_dividends(session, cache):
    end_year = datetime.now(TZ).year - 1
    start_year = 2002
    processed = cache.setdefault("processed", {})
    dividends_cache = cache.setdefault("dividends", {})
    for typek in ("sii", "otc"):
        market_blocked = False
        for year in range(end_year, start_year - 1, -1):
            key = f"dividend:{year}:{typek}"
            info = processed.get(key) or {}
            if info.get("status") == "ok":
                continue
            if recent_attempt(processed, key):
                market_blocked = True
                continue
            if market_blocked:
                processed[key] = {
                    "status": "retry", "error": "同市場最新年度查詢失敗，暫停本次較舊年度回補",
                    "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                }
                continue
            roc_year = year - 1911
            try:
                response = session.get(
                    MOPS_DIV, params={"step": "1", "TYPEK": typek, "YEAR": str(roc_year)},
                    timeout=20,
                    headers={"User-Agent": USER_AGENT, "Referer": "https://mops.twse.com.tw/mops/web/t05st09",
                             "Accept": "text/html,*/*"}
                )
                response.raise_for_status()
                text = response.content.decode("utf-8", errors="replace")
                if "FOR SECURITY REASONS" in text or "安全性考量" in text or len(text) < 500:
                    raise RuntimeError("MOPS 股利回應為安全檢查頁或空白頁")
                values = parse_mops_dividend(text, year)
                if not values:
                    raise RuntimeError("MOPS 股利頁未找到可辨識的公司代號與股利欄位")
                for code, years in values.items():
                    per_code = dividends_cache.setdefault(code, {})
                    for y, item in years.items():
                        per_code[y] = item
                processed[key] = {
                    "status": "ok", "rows": sum(len(v) for v in values.values()),
                    "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                }
                print(f"[fundamentals] annual dividends {year} {typek}: {sum(len(v) for v in values.values())} company-years")
            except Exception as exc:
                processed[key] = {
                    "status": "retry", "error": str(exc)[:240],
                    "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                }
                market_blocked = True
                print(f"[fundamentals] annual dividends unavailable {year} {typek}: {exc}")
            cache_write(cache)
            time.sleep(1.5)
    cache_write(cache)
def current_dividend_rows(session):
    sources = [
        ("TWSE 股利分派", f"{TWSE}/opendata/t187ap45_L"),
        ("TPEx 股利分派", f"{TPEX}/mopsfin_t187ap39_O"),
    ]
    output = {}
    for source, url in sources:
        try:
            rows = fetch_json(session, url)
        except Exception as exc:
            print(f"[fundamentals] current dividend source unavailable ({source}): {exc}")
            continue
        print(f"[fundamentals] current dividend source {source}: {len(rows)} rows")
        by_period = {}
        for row in rows:
            code = code_text(first_value(row, ["公司代號", "證券代號", "股票代號", "SecuritiesCompanyCode"]))
            roc_year = number(first_value(row, ["股利年度", "年度"]))
            if not code or roc_year is None:
                continue
            year = int(roc_year) + (1911 if roc_year < 300 else 0)
            period = normalize_text(first_value(row, ["股利所屬年(季)度", "期別", "股利所屬期間"]) or "年度")
            cash_values = []
            stock_values = []
            for key, raw in row.items():
                label = normalize_text(key)
                if "/股" not in label and "元/股" not in label and "元／股" not in label:
                    continue
                value = number(raw)
                if value is None:
                    continue
                if "現金" in label and ("股利" in label or "發放" in label):
                    cash_values.append(value)
                elif "配股" in label or "股票股利" in label:
                    stock_values.append(value)
            if not cash_values and not stock_values:
                continue
            progress = normalize_text(first_value(row, ["決議（擬議）進度", "決議(擬議)進度", "決議進度"]) or "")
            date = normalize_text(first_value(row, ["出表日期", "資料日期"]) or "")
            priority = 3 if "股東會確認" in progress else 2 if "董事會決議" in progress else 1
            token = (code, year, period)
            existing = by_period.get(token)
            if existing is None or (priority, date) >= (existing["priority"], existing["date"]):
                by_period[token] = {
                    "priority": priority, "date": date,
                    "cash": sum(cash_values), "stock": sum(stock_values),
                    "name": first_value(row, ["公司名稱", "公司簡稱", "證券名稱"])
                }
        grouped = {}
        for (code, year, period), item in by_period.items():
            record = grouped.setdefault((code, year), {
                "year": year, "cash": 0.0, "stock": 0.0, "total": 0.0,
                "name": item["name"], "source": source
            })
            record["cash"] += item["cash"]
            record["stock"] += item["stock"]
        for (code, year), record in grouped.items():
            record["total"] = record["cash"] + record["stock"]
            output.setdefault(code, {})[str(year)] = record
    return output


def flatten_mops_titles(nodes, parents=()):
    columns = []
    for node in nodes or []:
        if isinstance(node, dict):
            main = normalize_text(node.get("main") or node.get("title") or "")
            subs = node.get("sub") or []
            if subs:
                columns.extend(flatten_mops_titles(subs, parents + ((main,) if main else ())))
            else:
                columns.append(" ".join(x for x in parents + ((main,) if main else ()) if x))
        else:
            columns.append(" ".join(x for x in parents + (normalize_text(node),) if x))
    return columns


def annual_eps_from_mops_result(payload, gregorian_year):
    result = payload.get("result") if isinstance(payload, dict) else None
    if not isinstance(result, dict):
        return None
    titles = flatten_mops_titles(result.get("titles") or [])
    try:
        item_index = next(i for i, title in enumerate(titles) if title.replace(" ", "") in ("會計項目", "項目"))
    except StopIteration:
        raise RuntimeError("MOPS 年度財報標題缺少會計項目欄")

    roc_year = gregorian_year - 1911
    annual_tags = (
        f"{roc_year}年度",
        f"{roc_year}年01月01日至{roc_year}年12月31日",
        f"{roc_year}年1月1日至{roc_year}年12月31日"
    )
    candidates = []
    for i, title in enumerate(titles):
        compact = title.replace(" ", "")
        if not any(tag in compact for tag in annual_tags) or "%" in compact:
            continue
        # Q4 individual statements expose the full-year cumulative column alongside the standalone quarter.
        priority = 2 if ("金額" in compact or compact.endswith("年度")) else 1
        candidates.append((priority, i))
    if not candidates:
        raise RuntimeError(f"MOPS {gregorian_year} 年第 4 季報表找不到 {annual_tag} 欄")
    value_index = max(candidates)[1]

    eps_values = []
    for row in result.get("reportList") or []:
        if not isinstance(row, list) or item_index >= len(row) or value_index >= len(row):
            continue
        label = normalize_text(row[item_index]).replace(" ", "")
        if label not in ("基本每股盈餘", "每股盈餘"):
            continue
        eps = number(row[value_index])
        if eps is not None:
            eps_values.append(eps)
    if not eps_values:
        raise RuntimeError(f"MOPS {gregorian_year} 年報找不到基本每股盈餘數值")
    return {
        "year": gregorian_year,
        "value": eps_values[-1],
        "source": "MOPS 個股年度綜合損益表 t164sb04",
        "report_type": normalize_text(result.get("reportType")),
        "report_date": f"{gregorian_year}-12-31"
    }


def fetch_mops_annual_eps(session, items, cache, max_requests=220):
    """Retrieve the official annual EPS column from each company's Q4 MOPS income statement."""
    endpoint = "https://mops.twse.com.tw/mops/api/t164sb04"
    history = cache.setdefault("mops_eps", {})
    processed = cache.setdefault("processed", {})
    current_year = datetime.now(TZ).year - 1
    years = list(range(current_year, 2012, -1))
    seen = set()
    codes = []
    for item in sorted(items, key=lambda x: str(x.get("draw_date") or ""), reverse=True):
        code = code_text(item.get("code"))
        if code and code not in seen:
            seen.add(code)
            codes.append(code)

    requests_used = 0
    obtained = 0
    empty = 0
    errors = 0
    consecutive_errors = 0
    for code in codes:
        for year in years:
            key = f"mops_annual_eps:{code}:{year}"
            state = processed.get(key) or {}
            if state.get("status") in ("ok", "empty"):
                continue
            if recent_attempt(processed, key, days=14):
                continue
            if requests_used >= max_requests:
                cache_write(cache)
                print(f"[fundamentals] MOPS annual EPS budget reached ({requests_used}/{max_requests}); remaining company-years continue next run")
                print(f"[fundamentals] MOPS annual EPS partial: obtained={obtained}, empty={empty}, errors={errors}")
                return

            body = {
                "companyId": code,
                "dataType": "2",
                "year": str(year - 1911),
                "season": "4",
                "subsidiaryCompanyId": ""
            }
            try:
                response = session.post(
                    endpoint,
                    json=body,
                    timeout=25,
                    headers={
                        "User-Agent": USER_AGENT,
                        "Content-Type": "application/json",
                        "Accept": "application/json,text/plain,*/*",
                        "Accept-Encoding": "gzip",
                        "Referer": "https://mops.twse.com.tw/mops/#/web/t164sb04",
                        "Origin": "https://mops.twse.com.tw"
                    }
                )
                response.raise_for_status()
                payload = response.json()
                response_code = payload.get("code") if isinstance(payload, dict) else None
                if response_code in (406, 404):
                    empty += 1
                    processed[key] = {
                        "status": "empty", "reason": normalize_text(payload.get("message") or "無該年度公開財報"),
                        "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                    }
                    consecutive_errors = 0
                elif response_code == 200:
                    record = annual_eps_from_mops_result(payload, year)
                    if record is None:
                        empty += 1
                        processed[key] = {
                            "status": "empty", "reason": "該年度尚無財報資料",
                            "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                        }
                    else:
                        history.setdefault(code, {})[str(year)] = record
                        obtained += 1
                        processed[key] = {
                            "status": "ok", "value": record["value"],
                            "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                        }
                    consecutive_errors = 0
                else:
                    message = normalize_text(payload.get("message") if isinstance(payload, dict) else "")
                    raise RuntimeError(f"MOPS API code={response_code}: {message[:180]}")
            except Exception as exc:
                errors += 1
                consecutive_errors += 1
                processed[key] = {
                    "status": "retry", "error": str(exc)[:240],
                    "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                }
                print(f"[fundamentals] MOPS annual EPS {code} {year} unavailable: {exc}")
                if consecutive_errors >= 3:
                    cache_write(cache)
                    print("[fundamentals] MOPS annual EPS halted after 3 consecutive upstream errors; remaining work continues next schedule")
                    return
            requests_used += 1
            if requests_used % 20 == 0:
                cache_write(cache)
            time.sleep(0.25)
        # Newer fiscal years are most useful for IPO reviews; move to the next symbol after its history.
    cache_write(cache)
    print(f"[fundamentals] MOPS annual EPS complete: requests={requests_used}, obtained={obtained}, empty={empty}, errors={errors}, symbols={len(codes)}")


def finmind_year(value, fallback_date=None):
    text = normalize_text(value)
    match = re.search(r"(\d{3,4})", text)
    if match:
        year = int(match.group(1))
        return year + 1911 if year < 300 else year
    if fallback_date:
        match = re.match(r"(\d{4})", str(fallback_date))
        if match:
            return int(match.group(1))
    return None

def fetch_finmind_history(session, items, cache, max_requests=250):
    """Fetch per-symbol historical EPS/dividends, storing derived annual values only."""
    base = "https://api.finmindtrade.com/api/v4/data"
    token = os.getenv("FINMIND_TOKEN")
    processed = cache.setdefault("processed", {})
    eps_cache = cache.setdefault("eps", {})
    dividend_cache = cache.setdefault("dividends", {})
    today = datetime.now(TZ).date().isoformat()
    symbols = sorted({code_text(item.get("code")) for item in items if code_text(item.get("code"))})
    used = 0
    successes = {"eps": 0, "dividends": 0}
    empty = {"eps": 0, "dividends": 0}
    errors = 0

    for code in symbols:
        for dataset, kind, start_date in (
            ("TaiwanStockDividend", "dividends", "2005-01-01"),
        ):
            key = f"finmind:{kind}_v2:{code}"
            state = processed.get(key) or {}
            if state.get("status") == "ok":
                continue
            if recent_attempt(processed, key, days=7):
                continue
            if used >= max_requests:
                print(f"[fundamentals] FinMind request budget reached ({used}/{max_requests}); remaining codes will continue next scheduled run")
                cache_write(cache)
                print(f"[fundamentals] FinMind partial: requests={used}, EPS symbols={successes['eps']}, dividend symbols={successes['dividends']}, empty={empty}, errors={errors}")
                return

            params = {
                "dataset": dataset,
                "data_id": code,
                "start_date": start_date,
                "end_date": today,
            }
            if token:
                params["token"] = token
            try:
                response = session.get(base, params=params, timeout=25)
                response.raise_for_status()
                payload = response.json()
                if payload.get("status") not in (None, 200):
                    raise RuntimeError(str(payload.get("msg") or payload.get("message") or payload.get("status"))[:200])
                rows = payload.get("data") or []
                if not isinstance(rows, list):
                    raise RuntimeError("FinMind data 欄位格式不正確")

                if kind == "eps":
                    years = {}
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        report_date = normalize_text(row.get("date"))
                        # FinMind's EPS row is reported at quarter end; 12/31 is the full-year report.
                        if not re.match(r"^\d{4}-12-31$", report_date):
                            continue
                        row_type = normalize_text(row.get("type"))
                        origin = normalize_text(row.get("origin_name"))
                        if row_type.upper() != "EPS" and "基本每股盈餘" not in origin:
                            continue
                        value = number(row.get("value"))
                        if value is None:
                            continue
                        year = int(report_date[:4])
                        years[str(year)] = {
                            "year": year,
                            "value": value,
                            "source": "FinMind TaiwanStockFinancialStatements",
                            "report_date": report_date,
                        }
                    if years:
                        target = eps_cache.setdefault(code, {})
                        target.update(years)
                        successes["eps"] += 1
                        processed[key] = {
                            "status": "ok", "rows": len(rows), "years": sorted(years),
                            "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                        }
                    else:
                        empty["eps"] += 1
                        processed[key] = {
                            "status": "empty", "rows": len(rows),
                            "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                        }
                else:
                    grouped = {}
                    seen = set()
                    for row in rows:
                        if not isinstance(row, dict):
                            continue
                        year = finmind_year(row.get("year"), row.get("date"))
                        if year is None:
                            continue
                        cash_earnings = number(row.get("CashEarningsDistribution"))
                        cash_surplus = number(row.get("CashStatutorySurplus"))
                        stock_earnings = number(row.get("StockEarningsDistribution"))
                        stock_surplus = number(row.get("StockStatutorySurplus"))
                        if all(value is None for value in (cash_earnings, cash_surplus, stock_earnings, stock_surplus)):
                            continue
                        cash = (cash_earnings or 0.0) + (cash_surplus or 0.0)
                        stock = (stock_earnings or 0.0) + (stock_surplus or 0.0)
                        token_key = (year, normalize_text(row.get("date")), cash, stock)
                        if token_key in seen:
                            continue
                        seen.add(token_key)
                        record = grouped.setdefault(str(year), {
                            "year": year, "cash": 0.0, "stock": 0.0, "total": 0.0,
                            "source": "FinMind TaiwanStockDividend"
                        })
                        record["cash"] += cash
                        record["stock"] += stock
                    for record in grouped.values():
                        record["total"] = round(record["cash"] + record["stock"], 6)
                    if grouped:
                        target = dividend_cache.setdefault(code, {})
                        for year, record in grouped.items():
                            # Retain official TWSE/TPEx rows if that same year is already present.
                            previous = target.get(year)
                            if not previous or "TWSE" not in str(previous.get("source")) and "TPEx" not in str(previous.get("source")):
                                target[year] = record
                        successes["dividends"] += 1
                        processed[key] = {
                            "status": "ok", "rows": len(rows), "years": sorted(grouped, key=int),
                            "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                        }
                    else:
                        empty["dividends"] += 1
                        processed[key] = {
                            "status": "empty", "rows": len(rows),
                            "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                        }
            except Exception as exc:
                errors += 1
                processed[key] = {
                    "status": "retry", "error": str(exc)[:240],
                    "attempted_at": datetime.now(TZ).isoformat(timespec="seconds")
                }
                print(f"[fundamentals] FinMind {kind} {code} unavailable: {exc}")
            used += 1
            if used % 20 == 0:
                cache_write(cache)
            time.sleep(0.25)

    cache_write(cache)
    print(f"[fundamentals] FinMind complete: requests={used}, EPS symbols={successes['eps']}, dividend symbols={successes['dividends']}, empty={empty}, errors={errors}, token={'yes' if token else 'no'}")


def holdings_sources(session):
    sources = [
        ("TWSE 上市公司董監持股", f"{TWSE}/opendata/t187ap11_L"),
        ("TWSE 公發公司董監持股", f"{TWSE}/opendata/t187ap11_P"),
        ("TPEx 上櫃董監持股", f"{TPEX}/mopsfin_t187ap11_O"),
        ("TPEx 興櫃董監持股", f"{TPEX}/mopsfin_t187ap11_R"),
    ]
    holdings = {}
    dates = {}
    for source, url in sources:
        try:
            rows = fetch_json(session, url)
        except Exception as exc:
            print(f"[fundamentals] holdings source unavailable ({source}): {exc}")
            continue
        print(f"[fundamentals] holdings source {source}: {len(rows)} rows")
        for row in rows:
            code = code_text(first_value(row, ["公司代號", "證券代號", "股票代號", "Code"]))
            title = normalize_text(first_value(row, ["職稱", "職務"]) or "")
            name = normalize_text(first_value(row, ["姓名", "持有人"]))
            if not code or not name:
                continue
            if "法人代表人" in title or not ("董事" in title or "監察人" in title):
                continue
            held = number(first_value(row, ["目前持股", "目前持股股數", "持股數"]))
            if held is None:
                continue
            # A person can appear under more than one role; deduplicate by name and keep the largest disclosed balance.
            current = holdings.setdefault(code, {})
            current[name] = max(current.get(name, 0.0), held)
            date = first_value(row, ["資料年月", "出表日期", "資料日期"])
            if date:
                dates[code] = normalize_text(date)
    return holdings, dates

def parse_foreign_rows(rows):
    out = {}
    for row in rows:
        code = code_text(first_value(row, ["證券代號", "公司代號", "股票代號", "代號", "Code", "StockNo", "SecuritiesCompanyCode"]))
        if not code:
            continue
        pct = number(first_value(row, [
            "IssuePct", "ForeignOwnershipPct", "foreign_ratio", "foreign_holding_ratio",
            "全體外資及陸資持股比率", "外資及陸資持股比率", "外資持股比例"
        ]))
        if pct is None:
            for key, value in row.items():
                label = normalize_text(key)
                if ("持股比率" in label or "持股比例" in label or "holdingratio" in label.lower()
                        or "sharesheldper" in label.lower() or "percentageofsharesoc/fmiheld" in label.lower()):
                    if "外資" in label or "僑外資" in label or "foreign" in label.lower() or "percentageofsharesoc/fmiheld" in label.lower():
                        pct = number(value)
                        if pct is not None:
                            break
        if pct is None:
            held = number(first_value(row, [
                "SharesHeld", "CurrentlySharesOC/FIHeld", "全體外資及陸資持有股數"
            ]))
            issued = number(first_value(row, [
                "IssuedShares", "NumberOfSharesIssued", "發行股數"
            ]))
            if held is not None and issued:
                pct = held / issued * 100.0
        if pct is not None:
            out[code] = pct
    return out

def foreign_holdings(session):
    out = {}
    # TWSE RWD per-stock foreign holding table; this is distinct from foreign net buying/selling.
    date = datetime.now(TZ).strftime("%Y%m%d")
    try:
        response = session.get(
            "https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS",
            params={"response": "json", "date": date, "selectType": "ALLBUT0999"},
            timeout=35
        )
        response.raise_for_status()
        payload = response.json()
        rows = json_rows(payload)
        if not rows and isinstance(payload, dict) and isinstance(payload.get("data"), list) and isinstance(payload.get("fields"), list):
            rows = [dict(zip(payload["fields"], r)) for r in payload["data"]]
        if not rows:
            tables = payload.get("tables") if isinstance(payload, dict) else None
            print(f"[fundamentals] TWSE foreign response empty: keys={list(payload.keys()) if isinstance(payload, dict) else type(payload).__name__}; fields={payload.get('fields') if isinstance(payload, dict) else None}; tables={len(tables) if isinstance(tables, list) else None}; data_rows={len(payload.get('data') or []) if isinstance(payload, dict) and isinstance(payload.get('data'), list) else None}")
            if isinstance(tables, list) and tables:
                print(f"[fundamentals] TWSE foreign first table keys={list(tables[0].keys()) if isinstance(tables[0], dict) else type(tables[0]).__name__}")
        else:
            print(f"[fundamentals] TWSE foreign first row fields={list(rows[0].keys())[:20]}")
        out.update(parse_foreign_rows(rows))
        print(f"[fundamentals] TWSE foreign holdings: {len(out)} codes")
    except Exception as exc:
        print(f"[fundamentals] TWSE foreign holdings unavailable: {exc}")
    try:
        rows = fetch_json(session, f"{TPEX}/tpex_3insti_qfii")
        tpex = parse_foreign_rows(rows)
        out.update(tpex)
        print(f"[fundamentals] TPEx foreign holdings: {len(tpex)} codes")
    except Exception as exc:
        print(f"[fundamentals] TPEx foreign holdings unavailable: {exc}")
    return out

def load_company_business_overrides():
    """Load manually verified business descriptions from official TWSE documents."""
    path = os.path.join("data", "company_business_overrides.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        print(f"[fundamentals] business overrides unavailable: {exc}")
        return {}
    if not isinstance(raw, dict):
        print("[fundamentals] business overrides ignored: root must be an object")
        return {}

    valid = {}
    for key, record in raw.items():
        if not isinstance(record, dict):
            continue
        code = code_text(record.get("code") or key)
        business = normalize_text(record.get("business"))
        source_url = normalize_text(record.get("source_url"))
        source_type = normalize_text(record.get("source_type"))
        if not code or not business or not source_url.startswith("https://") or not source_type:
            print(f"[fundamentals] business override skipped for {key}: missing code/business/official HTTPS source")
            continue
        valid[code] = {
            "business": business,
            "business_source": normalize_text(record.get("source_name")) or "臺灣證券交易所公開說明書摘要",
            "business_source_url": source_url,
            "business_source_type": source_type,
            "business_document_date": normalize_text(record.get("document_date")),
            "business_retrieved_at": normalize_text(record.get("verified_at")) or datetime.now(TZ).isoformat(timespec="seconds")
        }
        # Some delisted / acquired IPO candidates no longer appear in the active
        # TWSE/TPEx profile feeds. Preserve verified official profile fields
        # supplied alongside their business override (e.g. capital and industry).
        for field in ("industry", "industry_code", "capital", "shares_outstanding", "auditor", "website", "profile_date"):
            value = record.get(field)
            if value not in (None, ""):
                valid[code][field] = value
    return valid


def enrich_items(items):
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT, "Accept": "application/json,text/html,*/*"})
    cache = cache_read()

    profiles = profile_records(session)
    # Merge fresh profile rows with cached optional fields, including previously verified MOPS business text.
    profile_cache = cache.setdefault("profiles", {})
    for code, profile in profiles.items():
        previous = profile_cache.get(code, {})
        # Keep metadata added by other enrichment stages (for example the
        # verified MOPS business source URL and retrieval timestamp). Replacing
        # the cache with only profile_records() fields silently discarded those
        # extra keys on the next scheduled run.
        merged_profile = dict(previous)
        for key, value in profile.items():
            if value not in (None, ""):
                merged_profile[key] = value
            elif key not in merged_profile:
                merged_profile[key] = value
        profile_cache[code] = merged_profile

    # Retrieve each IPO candidate's self-reported primary business from official MOPS company basic data.
    fetch_mops_business(session, items, cache, max_requests=160)

    # Prefer manually verified official exchange / issuer documents over stale cached business text.
    # MOPS remains the fallback for symbols without a curated official override.
    business_overrides = load_company_business_overrides()
    for code, record in business_overrides.items():
        profile = profile_cache.setdefault(code, {})
        profile.update(record)
    print(f"[fundamentals] verified official business overrides loaded: {len(business_overrides)}")

    # One official MOPS Q4 summary request per market/year supplies annual EPS for all companies.
    fetch_annual_eps(session, cache)
    # FinMind is retained for non-commercial historical dividend summaries only.
    fetch_finmind_history(session, items, cache, max_requests=250)
    current_dividends = current_dividend_rows(session)
    dividends_cache = cache.setdefault("dividends", {})
    for code, years in current_dividends.items():
        per_code = dividends_cache.setdefault(code, {})
        for year, record in years.items():
            per_code[year] = record
    cache_write(cache)
    historical_dividends = cache.get("dividends", {})
    eps_history = cache.get("mops_eps", {})
    director_shares, ownership_dates = holdings_sources(session)
    foreign_pct = foreign_holdings(session)

    for item in items:
        code = code_text(item.get("code"))
        if not code:
            continue
        profile = cache.get("profiles", {}).get(code, {})
        for field in ("business", "business_source", "business_source_url", "business_source_type", "business_retrieved_at", "business_document_date", "industry", "capital", "auditor", "website", "profile_date", "industry_code"):
            if profile.get(field) not in (None, ""):
                item[field] = profile[field]
        issued = profile.get("shares_outstanding")
        if issued is not None and issued <= 0:
            issued = None

        # Prefer historical MOPS dividend annual records, then add the latest official MOPS distribution period.
        div_map = dict(historical_dividends.get(code, {}))
        for year, record in current_dividends.get(code, {}).items():
            if year not in div_map or int(year) >= datetime.now(TZ).year:
                div_map[year] = record
        item["dividends"] = sorted(
            [v for v in div_map.values() if isinstance(v, dict) and number(v.get("total")) is not None],
            key=lambda x: int(x.get("year", 0))
        )

        item["eps"] = sorted(
            [v for v in eps_history.get(code, {}).values() if isinstance(v, dict) and number(v.get("value")) is not None],
            key=lambda x: int(x.get("year", 0))
        )

        per_person = director_shares.get(code, {})
        director_total = sum(per_person.values()) if per_person else None
        director_pct = (director_total / issued * 100.0) if director_total is not None and issued else None
        foreign = foreign_pct.get(code)
        other = None
        if director_pct is not None and foreign is not None:
            other = max(0.0, 100.0 - director_pct - foreign)
        item["ownership"] = {
            "directors": round(director_pct, 2) if director_pct is not None else None,
            "directors_shares": director_total,
            "foreign": round(foreign, 2) if foreign is not None else None,
            "other": round(other, 2) if other is not None else None,
            "date": ownership_dates.get(code)
        }
    print(f"[fundamentals] enrichment complete: {len(items)} IPO calendar rows, {len(profiles)} profiles, {len(eps_history)} EPS symbols, {len(historical_dividends)} dividend symbols")
    return items
