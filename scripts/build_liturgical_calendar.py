#!/usr/bin/env python3
"""Build a local structured calendar from the official Archdiocese of Hanoi monthly pages."""
from __future__ import annotations
import calendar
import json
import re
import sys
import time
from datetime import datetime, timezone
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
COLOR_RE = re.compile(r"^Màu phụng vụ\s*:\s*(.+)$", re.I)
RANK_RE = re.compile(r"^Bậc lễ\s*:\s*(.+)$", re.I)

def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value.replace("\xa0", " ").replace("\u200b", "")).strip()

def extract_content(soup: BeautifulSoup):
    # The TGP month article mixes linked date headings with ordinary text
    # blocks. The theme's .entry-content selector only returned the linked
    # date/readings subset, so use the complete visible body after removing
    # navigation, scripts, widgets and footer chrome.
    node = soup.body or soup
    for unwanted in node.select(
        "script,style,form,header,nav,footer,aside,.site-header,.site-footer,"
        ".main-navigation,.secondary,.sidebar,.widget-area,.sharedaddy,"
        ".jp-relatedposts,.post-navigation,.navigation"
    ):
        unwanted.decompose()
    return node

def paragraph_lines(node):
    # TGP renders each date as a linked heading, followed by separate text nodes.
    # Use the visible DOM text stream instead of only paragraph tags so linked
    # headings, emphasis spans, readings and notes are all retained in order.
    result = []
    for value in node.stripped_strings:
        text = clean(str(value))
        if text and (not result or result[-1] != text):
            result.append(text)
    return result

def parse_month(year, month, label, slug, session):
    url = BASE + slug
    response = session.get(url, timeout=60)
    response.raise_for_status()
    response.encoding = response.apparent_encoding or "utf-8"
    soup = BeautifulSoup(response.text, "html.parser")
    content = extract_content(soup)
    lines = paragraph_lines(content)
    page_title = clean(soup.title.get_text(" ", strip=True)) if soup.title else ""
    joined = "\n".join(lines)

    expected_year = str(year)
    wrong_year = (year == 2026 and month == 11 and
                  ("2025 - 2026" in joined or "2025-2026" in joined or "2025–2026" in joined))
    no_data = "Chưa có dữ liệu cho tháng này" in joined

    days_in_month = calendar.monthrange(year, month)[1]
    record = {
        "year": year, "month": month, "label": label,
        "daysInMonth": days_in_month, "complete": False,
        "sourceUrl": url, "pageTitle": page_title,
        "available": False, "sourceIssue": None,
        "intentionTitle": "", "intentionText": "", "monthThemes": [],
        "seasonSummary": [], "days": [], "sourceNotes": []
    }
    if wrong_year:
        record["sourceIssue"] = "Liên kết tháng 11/2026 hiện mở trang mang tiêu đề Lịch Phụng Vụ Công Giáo 2025–2026; không sử dụng dữ liệu sai niên lịch."
        return record
    if no_data:
        record["sourceIssue"] = "Trang TGP Hà Nội ghi rõ: Chưa có dữ liệu cho tháng này."
        return record

    # Confirm that the selected content actually contains linked date headings.
    # If the theme wraps the article differently, inspect all visible anchors.
    if not any(DAY_RE.match(line) for line in lines):
        anchor_lines = [clean(a.get_text(" ", strip=True)) for a in soup.find_all("a")]
        lines = anchor_lines + lines
    first_day_index = None
    for index, line in enumerate(lines):
        if DAY_RE.match(line):
            first_day_index = index
            break

    if first_day_index is None:
        date_links = [
            clean(a.get_text(" ", strip=True))
            for a in soup.find_all("a")
            if "ngày" in clean(a.get_text(" ", strip=True)).lower()
        ][:12]
        record["sourceIssue"] = "Không tìm thấy tiêu đề ngày trong nội dung. Liên kết có chữ Ngày quan sát được: " + " | ".join(date_links)
        return record

    intro = lines[:first_day_index]
    for i, line in enumerate(intro):
        if "Cầu nguyện theo ý Đức Thánh Cha" in line:
            if i + 1 < len(intro):
                record["intentionTitle"] = intro[i + 1]
            if i + 2 < len(intro):
                record["intentionText"] = intro[i + 2]
            break
    record["monthThemes"] = [
        x for x in intro
        if x.isupper() and len(x) > 5 and
        "LỊCH PHỤNG VỤ" not in x and "THÁNG " in x
    ]
    record["sourceNotes"] = [
        x for x in intro
        if x and x not in record["monthThemes"] and
        "Cầu nguyện theo ý Đức Thánh Cha" not in x and
        x not in (record["intentionTitle"], record["intentionText"])
    ]

    current = None
    waiting_for_color_value = False
    for line in lines[first_day_index:]:
        match = DAY_RE.match(line)
        if match:
            if current:
                record["days"].append(current)
            current = {
                "day": int(match.group(1)),
                "heading": line,
                "cycle": line[match.end():].strip(),
                "rank": "", "color": "", "observances": [],
                "notes": [], "sourceText": []
            }
            current["sourceText"].append(line)
            waiting_for_color_value = False
            continue
        if current is None:
            continue
        current["sourceText"].append(line)
        rank = RANK_RE.match(line)
        color = COLOR_RE.match(line)
        if rank:
            current["rank"] = rank.group(1).strip()
        elif color:
            current["color"] = color.group(1).strip()
            waiting_for_color_value = not bool(current["color"])
        elif waiting_for_color_value:
            current["color"] = line.strip().rstrip(".")
            waiting_for_color_value = False
        elif line.lower().startswith(("views:", "xem thêm")):
            continue
        else:
            current["notes"].append(line)
            scripture = re.match(
                r"^(?:\\(Năm [IVX]+\\)\\s*)?(?:[1-3]\\s*)?(?:St|Xh|Lv|Ds|Đnl|Gs|Tl|R|Sm|V|Sb|Er|Nkm|Tb|Gđt|Est|Mcb|Tv|Cn|Gv|Dc|Kn|Hc|Is|Gr|Ac|Br|Ed|Đn|Hs|Ge|Am|Ab|Gn|Mk|Xp|Kg|Dcr|Ml|Mt|Mc|Lc|Ga|Cv|Rm|Cr|Gl|Ep|Pl|Cl|Tx|Tm|Tt|Plm|Dt|Gc|Pr|Kh)\\b",
                line, re.I
            )
            is_color_name = line.strip().rstrip(".") in {"Trắng", "Đỏ", "Xanh", "Tím", "Hồng"}
            if (not scripture and not is_color_name and
                    not re.match(r"^(Đọc |Không |Ca vịnh |Hướng dẫn |Bậc lễ:|Màu phụng vụ:)", line, re.I)
                    and len(line) > 2):
                current["observances"].append(line)

    if current:
                record["days"].append(current)
            current = {
                "day": int(match.group(1)),
                "heading": line,
                "cycle": line[match.end():].strip(),
                "rank": "", "color": "", "observances": [],
                "notes": [], "sourceText": []
            }
            current["sourceText"].append(line)
            continue
        if current is None:
            continue
        current["sourceText"].append(line)
        rank = RANK_RE.match(line)
        color = COLOR_RE.match(line)
        if rank:
            current["rank"] = rank.group(1).strip()
        elif color:
            current["color"] = color.group(1).strip()
        elif line.lower().startswith(("views:", "xem thêm")):
            continue
        else:
            current["notes"].append(line)
            # Keep source day names, memorials, solemnities and pastoral notes visible separately.
            if (not re.match(r"^(Đọc |Không |Ca vịnh |Hướng dẫn |Bậc lễ:|Màu phụng vụ:)", line, re.I)
                    and len(line) > 2):
                current["observances"].append(line)

    if current:
        record["days"].append(current)

    # The official month pages include monthly pastoral/liturgical notes after the daily list.
    last_day_end = max((i for i, line in enumerate(lines) if DAY_RE.match(line)), default=first_day_index)
    record["sourceNotes"].extend(
        x for x in lines[last_day_end + 1:]
        if x and not x.startswith(("Views:", "Tháng ", "LỊCH PHỤNG VỤ"))
    )
    seasons = []
    for day in record["days"]:
        text = day["heading"]
        for season in ("Mùa Vọng", "Mùa Giáng Sinh", "Mùa Chay", "Mùa Phục Sinh", "Thường niên", "Tuần Bát Nhật"):
            if season in text and season not in seasons:
                seasons.append(season)
    record["seasonSummary"] = seasons
    if len(record["days"]) < 20:
        raise RuntimeError(f"{label}: only {len(record['days'])} date entries parsed; inspect source HTML before publishing.")
    record["available"] = True
    record["complete"] = len(record["days"]) == days_in_month
    if not record["complete"]:
        record["sourceIssue"] = (
            f"Trang TGP Hà Nội hiện có {len(record['days'])}/{days_in_month} mục ngày cho tháng này; "
            "bảng chỉ hiển thị những ngày có trong nguồn, không tự bổ sung ngày còn thiếu."
        )
    record["coverage"] = {
        "days": len(record["days"]),
        "rank": sum(1 for day in record["days"] if day["rank"]),
        "color": sum(1 for day in record["days"] if day["color"])
    }
    return record

def main():
    output = Path(sys.argv[1] if len(sys.argv) > 1 else "data/liturgical-calendar-2026-2027.json")
    session = requests.Session()
    session.headers.update({
        "User-Agent": "Mozilla/5.0 (compatible; NUS-LiturgicalCalendar/1.0; +https://github.com/pqtuan399-maker/ALLLINIKNUS)",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.5"
    })
    months = []
    for year, month, label, slug in MONTHS:
        print(f"Fetching {label}: {BASE + slug}")
        months.append(parse_month(year, month, label, slug, session))
        time.sleep(0.8)
    result = {
        "title": "Lịch Phụng vụ Công giáo 2026–2027",
        "diocese": "Tổng Giáo phận Hà Nội",
        "sourceIndex": BASE + "lich-cong-giao-2026-2027/",
        "sourceReadAt": datetime.now(timezone.utc).isoformat(),
        "legend": {
            "Đ": "Đỏ", "X": "Xanh", "Tm": "Tím", "Tr": "Trắng", "H": "Hồng"
        },
        "months": months
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("Parsed month/day counts:")
    for item in months:
        coverage = item.get("coverage", {})
        print(
            f"  {item['label']}: {'OK' if item['available'] else 'UNAVAILABLE'} / "
            f"{len(item['days'])}/{item.get('daysInMonth', 0)} days / "
            f"rank {coverage.get('rank', 0)} / color {coverage.get('color', 0)} / "
            f"{item['sourceIssue'] or 'source parsed'}"
        )
    print(f"Wrote {output} ({output.stat().st_size} bytes)")

if __name__ == "__main__":
    main()
