import json
import os
import requests
from playwright.sync_api import sync_playwright

URL = "https://www.icaionlineregistration.org/launchbatchdetail.aspx"
STATE_FILE = "seen_batches.json"

# --- CONFIGURE YOUR BRANCH & COURSES ---
TARGET_REGION = "Southern"  # Central, Eastern, Foreign, Northern, Southern, Western
TARGET_POU = "CHENNAI"      # Partial, case-insensitive match (e.g., "CHENNAI", "JODHPUR")
TARGET_COURSES = [
    "ICITSS - Information Technology",
    "ICITSS - Orientation Course",
]
# ---------------------------------------

BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]


def send_telegram(text: str):
    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    resp = requests.post(
        api_url,
        json={
            "chat_id": CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=20,
    )
    resp.raise_for_status()


def load_state() -> dict:
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_state(state: dict):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def select_matching_option(select_locator, target_text: str):
    options = select_locator.locator("option").all_inner_texts()
    target_lower = target_text.strip().lower()

    for opt in options:
        if target_lower in opt.strip().lower() and "select" not in opt.lower():
            select_locator.select_option(label=opt)
            return opt

    raise ValueError(f"Could not find '{target_text}' in options: {options}")


def scrape_course(page, course_name: str) -> dict:
    page.goto(URL, wait_until="networkidle", timeout=60000)
    selects = page.locator("select")

    # 1. Select Region -> wait for Pou dropdown to populate
    select_matching_option(selects.nth(0), TARGET_REGION)
    page.wait_for_function(
        "document.querySelectorAll('select')[1]?.options.length > 1",
        timeout=20000,
    )

    # 2. Select Pou
    matched_pou = select_matching_option(selects.nth(1), TARGET_POU)
    page.wait_for_load_state("networkidle", timeout=20000)

    # 3. Select Course
    matched_course = select_matching_option(selects.nth(2), course_name)

    # 4. Click the green "Get List" button
    page.locator("input[value='Get List'], button:has-text('Get List')").first.click()
    page.wait_for_load_state("networkidle", timeout=20000)

    results = {}
    for row in page.locator("table tr").all():
        cells = [c.inner_text().strip() for c in row.locator("td").all()]
        if len(cells) >= 4 and cells[0] and "batch" not in cells[0].lower():
            batch_id = cells[0]
            seats = 0
            for cell in reversed(cells):
                if cell.isdigit():
                    seats = int(cell)
                    break

            results[batch_id] = {
                "pou": matched_pou,
                "course": matched_course,
                "summary": " | ".join(cells[:6]),
                "seats": seats,
            }

    return results


def main():
    previous = load_state()
    current_all = {}
    alerts = []
    errors = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()

        for course in TARGET_COURSES:
            try:
                batches = scrape_course(page, course)
                current_all.update(batches)
            except Exception as exc:
                print(f"[WARN] Failed scraping {course}: {exc}")
                errors.append(f"{course}: {exc}")

        browser.close()

    for batch_id, info in current_all.items():
        if batch_id not in previous:
            alerts.append(
                f"🆕 <b>NEW BATCH</b> ({info['course']})\n"
                f"<code>{info['summary']}</code>"
            )
        elif previous[batch_id].get("seats", 0) == 0 and info["seats"] > 0:
            alerts.append(
                f"♻️ <b>SEAT REOPENED</b> ({info['course']})\n"
                f"<code>{info['summary']}</code>"
            )

    if alerts:
        header = f"🚨 <b>ICAI ITOC Alert — {TARGET_POU}</b>\n\n"
        footer = f"\n\n👉 <a href='{URL}'>Open ICAI Registration Portal</a>"
        for i in range(0, len(alerts), 6):
            body = "\n\n".join(alerts[i : i + 6])
            send_telegram(header + body + footer)
    elif os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch":
        err_text = f"\n\n⚠️ Errors:\n<code>{'; '.join(errors)}</code>" if errors else ""
        send_telegram(
            f"ℹ️ <b>Manual Test Completed ({TARGET_POU})</b>\n"
            f"Found <b>{len(current_all)}</b> batches.{err_text}"
        )

    if current_all:
        save_state(current_all)


if __name__ == "__main__":
    main()
