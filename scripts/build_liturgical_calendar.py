#!/usr/bin/env python3
"""Build the structured calendar from official TGP Hanoi monthly liturgy pages.

The App Store listing identifies the companion mobile app and its user-facing
features; it does not expose a machine-readable calendar feed. Calendar facts
are therefore imported from the Archdiocese's own published monthly pages.
"""
from __future__ import annotations

import calendar
import json
import re
import sys
import time
from datetime import date, datetime, timezone
from urllib.parse import urljoin, urlparse
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE = "https://www.tonggiaophanhanoi.org/"
MONTHS = [
    (2026, 11, "Tháng Mười Một 2026", "thang-muoi-mot-2026/"),
    (2026, 12, "Tháng Mười Hai 2026", "thang-muoi-hai-2026-2/"),
    (2027, 1, "Tháng Giêng 2027", "thang-gieng-2027/"),
    (2027, 2, "Tháng Hai 2027", "thang-hai-2027/"),
    (2027, 3, "Tháng Ba 2027", "thang-ba-2027/"),
    (2027, 4, "Tháng Tư 2027", "thang-tu-2027/"),
    (2027, 5, "Tháng Năm 2027", "thang-nam-2027/"),
    (2027, 6, "Tháng Sáu 2027", "thang-sau-2027/"),
    (2027, 7, "Tháng Bảy 2027", "thang-bay-2027/"),
    (2027, 8, "Tháng Tám 2027", "thang-tam-2027/"),
    (2027, 9, "Tháng Chín 2027", "thang-chin-2027/"),
    (2027, 10, "Tháng Mười 2027", "thang-muoi-2027/"),
    (2027, 11, "Tháng Mười Một 2027", "thang-muoi-mot-2027/"),
    (2027, 12, "Tháng Mười Hai 2027", "thang-muoi-hai-2027/"),
]

DAY_RE = re.compile(r"^Ngày\s+0?(\d{1,2})(?:\s|$)", re.I)
COLOR_RE = re.compile(r"^Màu phụng vụ\s*:\s*(.*)$", re.I)
RANK_RE = re.compile(r"^Bậc lễ\s*:\s*(.+)$", re.I)
SCRIPTURE_BOOKS = (
    r"(?:Judic(?:es)?|Jdt|Tob|Tb|Esd|Ezr|Nkm|Ne|"
    r"St|Xh|Lv|Ds|Ðnl|Đnl|Ðn|Đn|Dn|Dt|Gs|Tl|"
    r"R|V|Sb|Er|Gđt|Est|Mcb|Tv|Cn|Gv|Qo|G|Dc|Kn|Hc|Is|Gr|Ac|Br|Ed|"
    r"Hs|Ge|Am|Ab|Gn|Mk|Xp|Kg|Dcr|Zc|Ml|Mt|Mc|Lc|Cv|Rm|Gl|Ep|Pl|Cl|"
    r"Tx|Tm|Tt|Plm|Gc|Pr|Kh|Cor|Cr|Mcb|Sm|Rg|Re|Jn|Ga|Pt|Jud|Jude)"
)
SCRIPTURE_RE = re.compile(
    r"^\s*(?:(?:\(Năm\s+[^)]+\)\s*:?\s*)|"
    r"(?:\(Bài\s+[IVX]+\)\s*:?\s*)|"
    r"(?:Lễ\s+(?:Nhất|Nhì|Ba|Đêm|Rạng\s+Đông|Ban\s+Ngày|Vọng)\s*:\s*))?"
    r"[\(\[]?\s*(?:[1-3]\s*)?" + SCRIPTURE_BOOKS + r"\s*\d",
    re.I,
)
SUGGESTED_RE = re.compile(r"^\s*Lễ\s+(?:Nhất|Nhì|Ba|Đêm|Rạng\s+Đông|Ban\s+Ngày|Vọng)\s*:", re.I)

COLOR_NAMES = {"Trắng", "Đỏ", "Xanh", "Tím", "Hồng", "Đen"}
WEEKDAYS_VI = (
    "Thứ Hai", "Thứ Ba", "Thứ Tư", "Thứ Năm",
    "Thứ Sáu", "Thứ Bảy", "Chúa Nhật",
)
WEEKDAY_INDEX = {
    "thứ hai": 0, "thứ ba": 1, "thứ tư": 2,
    "thứ năm": 3, "thứ sáu": 4, "thứ bảy": 5,
    "chúa nhật": 6, "chủ nhật": 6,
}
HEADING_WEEKDAY_RE = re.compile(
    r"^Ngày\s+0?(\d{1,2})(?:\s+\([^)]*\))?\s+"
    r"(Chúa Nhật|Chủ Nhật|Thứ Hai|Thứ Ba|Thứ Tư|Thứ Năm|Thứ Sáu|Thứ Bảy)",
    re.I,
)


def clean(value: str) -> str:
    return re.sub(
        r"\s+", " ",
        value.replace("\xa0", " ").replace("\u200b", "")
    ).strip()


def extract_calendar_content(soup: BeautifulSoup):
    # Read the visible document body, then anchor parsing at the actual
    # liturgical-calendar heading. The TGP page's .entry-content selector can
    # omit date headings because they are rendered as linked text blocks.
    node = soup.body or soup
    for unwanted in node.select(
        "script,style,form,nav,header,footer,aside,.sharedaddy,"
        ".jp-relatedposts,.widget-area"
    ):
        unwanted.decompose()
    return node

def visible_lines(node):
    result = []
    for value in node.stripped_strings:
        text = clean(str(value))
        if text and (not result or result[-1] != text):
            result.append(text)
    return result


def is_color_name(line: str) -> bool:
    return line.strip().rstrip(".").casefold() in {
        value.casefold() for value in COLOR_NAMES
    }


def normalize_color(value: str) -> str:
    candidate = clean(value).rstrip(".")
    for official_name in COLOR_NAMES:
        if candidate.casefold() == official_name.casefold():
            return official_name
    return ""


def month_snapshot_has_all_required_fields(month_record) -> bool:
    if not month_record or not month_record.get("available"):
        return False
    expected_days = int(month_record.get("daysInMonth", 0))
    days = month_record.get("days", [])
    if len(days) != expected_days:
        return False
    if {int(day.get("day", 0)) for day in days} != set(range(1, expected_days + 1)):
        return False
    return all(
        day.get("heading")
        and day.get("rank")
        and day.get("color")
        and day.get("readings")
        and day.get("sourceUrl")
        for day in days
    )


def fetch_day_page_color(session, url: str) -> str:
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (
        host == "tonggiaophanhanoi.org" or host.endswith(".tonggiaophanhanoi.org")
    ):
        return ""

    response = session.get(url, timeout=35)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    lines = visible_lines(extract_calendar_content(soup))

    for index, line in enumerate(lines):
        match = COLOR_RE.match(line)
        if not match:
            continue
        value = match.group(1).strip()
        if not value and index + 1 < len(lines):
            value = lines[index + 1]
        color = normalize_color(value)
        if color:
            return color
    return ""


def parse_month(year, month, label, slug, session, existing_month=None):
    url = BASE + slug
    days_in_month = calendar.monthrange(year, month)[1]

    # Skip only a genuinely complete month. A saved source URL alone is not
    # enough: every Gregorian date, color, rank and reading must be present.
    if month_snapshot_has_all_required_fields(existing_month):
        saved_days = existing_month.get("days", [])
        print(f"SKIP: {label}: all {len(saved_days)} days pass required-field checks.")
        return existing_month

    record = {
        "year": year,
        "month": month,
        "label": label,
        "daysInMonth": days_in_month,
        "complete": False,
        "sourceUrl": url,
        "pageTitle": "",
        "available": False,
        "sourceIssue": None,
        "intentionTitle": "",
        "intentionText": "",
        "monthThemes": [],
        "seasonSummary": [],
        "days": [],
        "sourceNotes": [],
    }

    response = None
    last_error = None
    retry_delays = (5, 10, 15)
    for attempt in range(4):
        try:
            response = session.get(url, timeout=40)
            response.raise_for_status()
            break
        except requests.RequestException as exc:
            last_error = exc
            response = None
            if attempt < len(retry_delays):
                time.sleep(retry_delays[attempt])
    if response is None:
        # Preserve a previously verified source snapshot when TGP temporarily
        # returns 520/5xx or rate-limits the importer. Never replace good
        # calendar data with an empty month just because one refresh failed.
        if existing_month and existing_month.get("available") and existing_month.get("days"):
            cached = dict(existing_month)
            cached.pop("refreshIssue", None)
            print(f"WARNING: {label}: retaining verified local snapshot after refresh failure.")
            return cached
        record["sourceIssue"] = (
            "Không tải được trang nguồn sau 4 lần thử: " + str(last_error)
        )
        print(f"WARNING: {label}: {record['sourceIssue']}")
        return record

    response.encoding = response.apparent_encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    content = extract_calendar_content(soup)
    body_lines = visible_lines(content)
    page_title = clean(soup.title.get_text(" ", strip=True)) if soup.title else ""
    record["pageTitle"] = page_title

    # Detect the wrong liturgical year before returning for a missing article
    # heading. The November 2026 URL has previously resolved to the 2025–2026
    # calendar, which must never be imported as 2026–2027 data.
    page_evidence = page_title + " " + " ".join(body_lines)
    if year == 2026 and month == 11 and any(
        token in page_evidence
        for token in ("2025 - 2026", "2025-2026", "2025–2026")
    ):
        record["sourceIssue"] = (
            "Liên kết tháng 11/2026 trên TGP Hà Nội hiện mở lịch niên "
            "2025–2026. Không dùng dữ liệu của niên lịch cũ."
        )
        return record

    # Isolate the actual article by its own heading, not the site-wide menu,
    # calendar sidebar or footer links that repeat old liturgical years.
    heading_index = next(
        (index for index, line in enumerate(body_lines)
         if "LỊCH PHỤNG VỤ CÔNG GIÁO" in line.upper()),
        None,
    )
    if heading_index is None:
        first_visible_day = next(
            (index for index, line in enumerate(body_lines) if DAY_RE.match(line)),
            None,
        )
        if first_visible_day is None:
            record["sourceIssue"] = "Không tìm thấy tiêu đề lịch hoặc mục ngày trong trang nguồn."
            return record
        lines = body_lines[first_visible_day:]
    else:
        lines = body_lines[heading_index:]

    article_text = "\n".join(lines)
    calendar_heading = lines[0] if lines else ""

    # The November 2026 URL currently opens a 2025–2026 calendar page.
    if year == 2026 and month == 11 and (
        "2025 - 2026" in calendar_heading
        or "2025-2026" in calendar_heading
        or "2025–2026" in calendar_heading
    ):
        record["sourceIssue"] = (
            "Liên kết tháng 11/2026 trên TGP Hà Nội hiện mở lịch niên "
            "2025–2026. Không dùng dữ liệu của niên lịch cũ."
        )
        return record

    if "Chưa có dữ liệu cho tháng này" in article_text:
        record["sourceIssue"] = (
            "Trang TGP Hà Nội ghi rõ: Chưa có dữ liệu cho tháng này."
        )
        return record

    first_day_index = next(
        (index for index, line in enumerate(lines) if DAY_RE.match(line)),
        None,
    )
    if first_day_index is None:
        record["sourceIssue"] = (
            "Không tìm thấy tiêu đề ngày trong nội dung bài viết của TGP Hà Nội."
        )
        return record

    intro = lines[:first_day_index]
    for index, line in enumerate(intro):
        if "Cầu nguyện theo ý Đức Thánh Cha" in line:
            if index + 1 < len(intro):
                record["intentionTitle"] = intro[index + 1]
            if index + 2 < len(intro):
                record["intentionText"] = intro[index + 2]
            break

    record["monthThemes"] = [
        line for line in intro
        if line.isupper()
        and len(line) > 5
        and "LỊCH PHỤNG VỤ" not in line
        and "THÁNG " in line
    ]
    record["sourceNotes"] = [
        line for line in intro
        if line
        and line not in record["monthThemes"]
        and "Cầu nguyện theo ý Đức Thánh Cha" not in line
        and line not in (record["intentionTitle"], record["intentionText"])
        and not line.startswith("Tháng ")
    ]

    # Each date heading is an official link to that day's complete liturgy/readings.
    # Capture the href from the same monthly source page; never synthesize a URL.
    day_source_urls = {}
    for anchor in soup.select("a[href]"):
        anchor_text = clean(anchor.get_text(" ", strip=True))
        day_match = DAY_RE.match(anchor_text)
        if day_match:
            day_source_urls[int(day_match.group(1))] = urljoin(response.url, anchor.get("href", ""))

    current = None
    waiting_for_color_value = False
    pending_reading_label = ""
    for line in lines[first_day_index:]:
        if line.lower().startswith("views:"):
            break

        match = DAY_RE.match(line)
        if match:
            if current is not None:
                record["days"].append(current)
            current = {
                "day": int(match.group(1)),
                "heading": line,
                "sourceUrl": day_source_urls.get(int(match.group(1)), ""),
                "cycle": line[match.end():].strip(),
                "rank": "",
                "color": "",
                "observances": [],
                "readings": [],
                "notes": [],
                "sourceText": [line],
            }
            waiting_for_color_value = False
            pending_reading_label = ""
            continue

        if current is None:
            continue

        current["sourceText"].append(line)
        rank_match = RANK_RE.match(line)
        color_match = COLOR_RE.match(line)

        if rank_match:
            current["rank"] = rank_match.group(1).strip()
            waiting_for_color_value = False
            continue

        if color_match:
            current["color"] = color_match.group(1).strip()
            waiting_for_color_value = not bool(current["color"])
            continue

        if waiting_for_color_value:
            current["color"] = line.strip().rstrip(".")
            waiting_for_color_value = False
            continue

        if line.lower().startswith(("views:", "xem thêm")):
            continue

        current["notes"].append(line)

        if SCRIPTURE_RE.match(line):
            reading = line
            if pending_reading_label:
                reading = pending_reading_label + ": " + line
            current["readings"].append(reading)
            pending_reading_label = ""
        elif SUGGESTED_RE.match(line):
            pending_reading_label = line.rstrip(":").strip()
        elif not is_color_name(line):
            # Preserve the source celebration and local diocesan notes; the
            # full unabridged lines remain available in sourceText as well.
            if len(line) > 2:
                current["observances"].append(line)

    if current is not None:
        record["days"].append(current)

    # A monthly page can omit a field even when the official linked day page
    # publishes it. Check only missing fields; do not replace verified month
    # values with a different reading cycle or secondary page content.
    for day in record["days"]:
        if day.get("color"):
            continue
        day_url = day.get("sourceUrl", "")
        if not day_url:
            continue
        try:
            official_color = fetch_day_page_color(session, day_url)
            if official_color:
                day["color"] = official_color
                day["colorSourceUrl"] = day_url
                day.setdefault("sourceText", []).append(
                    f"Màu phụng vụ (đối chiếu trang ngày TGP): {official_color}"
                )
                print(
                    f"  VERIFIED COLOR: {label} {int(day['day']):02d} "
                    f"from linked official day page: {official_color}"
                )
        except requests.RequestException as exc:
            day.setdefault("fieldIssues", []).append(
                "Không xác minh được màu áo lễ tại trang ngày: " + str(exc)
            )
            print(
                f"  WARNING: {label} {int(day['day']):02d}: "
                f"could not verify missing color from day page: {exc}"
            )

    seasons = []
    for day in record["days"]:
        day_text = day["heading"] + " " + " ".join(day["notes"])
        for season in (
            "Mùa Vọng",
            "Mùa Giáng Sinh",
            "Mùa Chay",
            "Mùa Phục Sinh",
            "Thường niên",
            "Tuần Bát Nhật",
        ):
            if season in day_text and season not in seasons:
                seasons.append(season)
    record["seasonSummary"] = seasons

    if len(record["days"]) < 20:
        raise RuntimeError(
            f"{label}: chỉ trích xuất được {len(record['days'])} mục ngày."
        )

    record["available"] = True
    missing_days = sorted(
        set(range(1, days_in_month + 1))
        - {int(day["day"]) for day in record["days"]}
    )
    missing_fields = []
    for day in record["days"]:
        day_number = int(day["day"])
        for field_name, field_label in (
            ("rank", "bậc lễ"),
            ("color", "màu áo lễ"),
            ("readings", "bài đọc"),
            ("sourceUrl", "liên kết nguồn ngày"),
        ):
            value = day.get(field_name)
            if not (bool(value) if field_name == "readings" else bool(str(value or "").strip())):
                missing_fields.append(f"ngày {day_number:02d} thiếu {field_label}")

    record["complete"] = (
        not missing_days
        and not missing_fields
        and len(record["days"]) == days_in_month
    )
    if missing_days or missing_fields:
        issues = []
        if missing_days:
            issues.append(
                f"Nguồn TGP Hà Nội hiện có {len(record['days'])}/{days_in_month} "
                f"ngày; chưa có dữ liệu cho ngày: {', '.join(map(str, missing_days))}"
            )
        if missing_fields:
            issues.append("Thiếu trường dữ liệu: " + "; ".join(missing_fields))
        existing_issue = record.get("sourceIssue")
        record["sourceIssue"] = ". ".join(
            part for part in (existing_issue, *issues) if part
        ) + ". Không tự suy đoán dữ liệu còn thiếu."

    record["coverage"] = {
        "days": len(record["days"]),
        "rank": sum(bool(day["rank"]) for day in record["days"]),
        "color": sum(bool(day["color"]) for day in record["days"]),
        "readings": sum(bool(day["readings"]) for day in record["days"]),
    }
    return record


def main():
    output = Path(
        sys.argv[1]
        if len(sys.argv) > 1
        else "data/liturgical-calendar-2026-2027.json"
    )
    existing_months = {}
    if output.exists():
        try:
            previous = json.loads(output.read_text(encoding="utf-8"))
            existing_months = {
                (int(item.get("year", 0)), int(item.get("month", 0))): item
                for item in previous.get("months", [])
            }
        except (OSError, ValueError, TypeError):
            existing_months = {}

    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (compatible; NUS-LiturgicalCalendar/1.1; "
            "+https://github.com/pqtuan399-maker/ALLLINIKNUS)"
        ),
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.5",
    })

    months = []
    for year, month, label, slug in MONTHS:
        print(f"Fetching {label}: {BASE + slug}")
        previous_month = existing_months.get((year, month))
        current_month = parse_month(year, month, label, slug, session, previous_month)

        # Never overwrite a verified month with an empty or shorter refresh result.
        # A month is only replaced by a complete new snapshot or a source result
        # with at least as many available days as the saved snapshot.
        if previous_month and previous_month.get("available") and previous_month.get("days"):
            previous_count = len(previous_month.get("days", []))
            current_count = len(current_month.get("days", []))
            previous_complete = bool(previous_month.get("complete"))
            current_complete = bool(current_month.get("complete"))
            previous_readings = int(
                previous_month.get("coverage", {}).get(
                    "readings",
                    sum(bool(day.get("readings")) for day in previous_month.get("days", []))
                )
            )
            current_readings = int(
                current_month.get("coverage", {}).get(
                    "readings",
                    sum(bool(day.get("readings")) for day in current_month.get("days", []))
                )
            )
            previous_missing_readings = [
                day.get("day") for day in previous_month.get("days", [])
                if not day.get("readings")
            ]
            current_missing_readings = [
                day.get("day") for day in current_month.get("days", [])
                if not day.get("readings")
            ]
            previous_color_count = int(
                previous_month.get("coverage", {}).get(
                    "color",
                    sum(bool(day.get("color")) for day in previous_month.get("days", []))
                )
            )
            current_color_count = int(
                current_month.get("coverage", {}).get(
                    "color",
                    sum(bool(day.get("color")) for day in current_month.get("days", []))
                )
            )
            previous_rank_count = int(
                previous_month.get("coverage", {}).get(
                    "rank",
                    sum(bool(day.get("rank")) for day in previous_month.get("days", []))
                )
            )
            current_rank_count = int(
                current_month.get("coverage", {}).get(
                    "rank",
                    sum(bool(day.get("rank")) for day in current_month.get("days", []))
                )
            )
            should_keep_previous = (
                not current_month.get("available")
                or current_count < previous_count
                or (previous_complete and not current_complete)
                or current_readings < previous_readings
                or current_color_count < previous_color_count
                or current_rank_count < previous_rank_count
                or (bool(current_missing_readings) and not previous_missing_readings)
            )
            if should_keep_previous:
                preserved = dict(previous_month)
                preserved.pop("refreshIssue", None)
                current_month = preserved
                print(
                    f"WARNING: {label}: retaining verified snapshot "
                    f"({previous_count} days, {previous_readings} reading entries); "
                    f"new parse has {current_count} days, {current_readings} reading entries."
                )

        months.append(current_month)
        time.sleep(3)

    # Store the Gregorian date and weekday explicitly for every published day.
    # Validate any weekday printed in the TGP heading against that date.
    for month_record in months:
        year = int(month_record.get("year", 0))
        month_number = int(month_record.get("month", 0))
        weekday_issues = []
        for day in month_record.get("days", []):
            try:
                gregorian = date(year, month_number, int(day["day"]))
            except (TypeError, ValueError, KeyError):
                continue
            day["gregorianDate"] = gregorian.isoformat()
            day["weekday"] = WEEKDAYS_VI[gregorian.weekday()]

            heading_match = HEADING_WEEKDAY_RE.match(day.get("heading", ""))
            if heading_match:
                heading_weekday = heading_match.group(2).casefold()
                expected_index = WEEKDAY_INDEX.get(heading_weekday)
                if expected_index is not None and expected_index != gregorian.weekday():
                    weekday_issues.append(
                        f"ngày {int(day['day']):02d}: tiêu đề ghi "
                        f"{heading_match.group(2)}, lịch Gregory là {day['weekday']}"
                    )

        if weekday_issues:
            month_record["complete"] = False
            month_record["weekdayValidationIssues"] = weekday_issues
            issue_text = "Sai khác ngày–thứ cần kiểm tra: " + "; ".join(weekday_issues)
            month_record["sourceIssue"] = ". ".join(
                part for part in (month_record.get("sourceIssue"), issue_text) if part
            )
            print(f"DATE VALIDATION WARNING: {month_record['label']}: {issue_text}")
        else:
            month_record.pop("weekdayValidationIssues", None)
            if month_snapshot_has_all_required_fields(month_record):
                month_record["complete"] = True

    result = {
        "title": "Lịch Phụng vụ Công giáo 2026–2027",
        "diocese": "Tổng Giáo phận Hà Nội",
        "sourceIndex": BASE + "lich-cong-giao-2026-2027/",
        "sourceReadAt": datetime.now(timezone.utc).isoformat(),
        "legend": {
            "Đ": "Đỏ",
            "X": "Xanh",
            "Tm": "Tím",
            "Tr": "Trắng",
            "H": "Hồng",
        },
        "months": months,
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    print("Parsed month/day coverage:")
    for item in months:
        coverage = item.get("coverage", {})
        weekday_count = sum(bool(day.get("weekday")) for day in item.get("days", []))
        print(
            f"  {item['label']}: "
            f"{'COMPLETE' if item['complete'] else ('AVAILABLE' if item['available'] else 'UNAVAILABLE')} "
            f"{len(item['days'])}/{item['daysInMonth']} days, "
            f"weekday labels {weekday_count}, "
            f"rank {coverage.get('rank', 0)}, "
            f"color {coverage.get('color', 0)}, "
            f"readings {coverage.get('readings', 0)}. "
            f"{item['sourceIssue'] or ''}"
        )
    print(f"Wrote {output} ({output.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
