import re
import json
from curl_cffi import requests
from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

app = FastAPI(title="Smart Campaign Scraper API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class ScrapeRequest(BaseModel):
    url: str

def normalize_url(raw_url: str) -> str:
    u = raw_url.strip()
    # إصلاح الرابط في حال قامت الواجهة بقص الشرطات المائلة
    if "whydonate.com" in u and "whydonate.com/" not in u:
        slug = u.split("whydonate.com")[-1].lstrip("/")
        return f"https://whydonate.com/fundraising/{slug}"
    if "gofundme.com" in u and "://gofundme.com" not in u:
        slug = u.split("gofundme.com")[-1].lstrip("/")
        return f"https://www.://gofundme.comf/{slug}"
    if "chuffed.org" in u and "chuffed.org/" not in u:
        slug = u.split("chuffed.org")[-1].lstrip("/")
        return f"https://chuffed.org{slug}"
    if not u.startswith("http"):
        u = "https://" + u.lstrip("/")
    return u

def parse_amount(val):
    if isinstance(val, (int, float)):
        return float(val)
    if not val:
        return 0.0
    cleaned = re.sub(r"[^\d.]", "", str(val))
    return float(cleaned) if cleaned else 0.0

def scrape_gofundme(url: str):
    slug = url.rstrip("/").split("/")[-1].split("?")[0]
    session = requests.Session(impersonate="chrome124")
    res = session.get(url, timeout=20)
    soup = BeautifulSoup(res.text, "html.parser")

    title = soup.find("h1").get_text(strip=True) if soup.find("h1") else slug
    organizer = "غير محدد"
    beneficiary = title
    raised, goal, currency, is_active = 0, 0, "EUR", True

    script_tag = soup.find("script", id="__NEXT_DATA__")
    if script_tag:
        data = json.loads(script_tag.string)
        campaign = data.get("props", {}).get("pageProps", {}).get("initialState", {}).get("feed", {}).get("campaign", {})
        if campaign:
            title = campaign.get("title", title)
            raised = campaign.get("current_amount", 0)
            goal = campaign.get("goal_amount", 0)
            currency = campaign.get("currencycode", "EUR")
            is_active = campaign.get("donations_enabled", True)
            org_obj = campaign.get("organizer", {})
            organizer = f"{org_obj.get('first_name', '')} {org_obj.get('last_name', '')}".strip() or organizer
            ben_obj = campaign.get("beneficiary", {})
            if ben_obj:
                beneficiary = f"{ben_obj.get('first_name', '')} {ben_obj.get('last_name', '')}".strip() or beneficiary

    donors = []
    offset = 0
    limit = 100
    while True:
        api_url = f"https://gateway.://gofundme.comweb-gateway/v1/feed/{slug}/donations?limit={limit}&offset={offset}&sort=recent"
        api_res = session.get(api_url, timeout=20)
        if api_res.status_code != 200:
            break
        items = api_res.json().get("references", {}).get("donations", [])
        if not items:
            break
        for d in items:
            donors.append({
                "name": d.get("name") or "Anonymous",
                "amount": float(d.get("amount", 0)),
                "currency": d.get("currencycode", currency),
                "date": d.get("created_at", ""),
                "note": d.get("comment", "")
            })
        if len(items) < limit:
            break
        offset += limit

    return {
        "platform": "GoFundMe",
        "title": title,
        "beneficiary": beneficiary,
        "organizer": organizer,
        "raised": raised,
        "goal": goal,
        "currency": currency,
        "status": "فعالة وتستقبل تبرعات" if is_active else "متوقفة / مكتملة",
        "donors": donors
    }

def scrape_chuffed(url: str):
    session = requests.Session(impersonate="chrome124")
    res = session.get(url, timeout=20)
    soup = BeautifulSoup(res.text, "html.parser")
    title = soup.find("h1").get_text(strip=True) if soup.find("h1") else "حملة Chuffed"

    organizer = "غير محدد"
    org_el = soup.find(string=re.compile(r"By\s+", re.I))
    if org_el:
        organizer = org_el.strip().replace("By ", "")

    id_match = re.search(r'"campaignId"\s*:\s*(\d+)', res.text) or re.search(r'campaign_id["\']?\s*[:=]\s*["\']?(\d+)', res.text)
    campaign_id = id_match.group(1) if id_match else None

    raised, goal, currency = 0, 0, "GBP"
    donors = []

    if campaign_id:
        gql_url = "https://chuffed.org"
        query = {
            "query": """
            query GetCampaignDonations($id: ID!, $limit: Int, $offset: Int) {
              campaign(id: $id) {
                title
                targetAmount { amount currency }
                totalRaised { amount currency }
                donations(limit: $limit, offset: $offset) {
                  nodes {
                    donorName
                    amount { amount currency }
                    createdAt
                    message
                  }
                }
              }
            }
            """,
            "variables": {"id": campaign_id, "limit": 1000, "offset": 0}
        }
        gql_res = session.post(gql_url, json=query, timeout=20)
        if gql_res.status_code == 200:
            camp_data = gql_res.json().get("data", {}).get("campaign", {})
            if camp_data:
                title = camp_data.get("title", title)
                raised = parse_amount(camp_data.get("totalRaised", {}).get("amount", 0))
                goal = parse_amount(camp_data.get("targetAmount", {}).get("amount", 0))
                currency = camp_data.get("totalRaised", {}).get("currency", "GBP")
                for n in camp_data.get("donations", {}).get("nodes", []):
                    amt_obj = n.get("amount") or {}
                    donors.append({
                        "name": n.get("donorName") or "Anonymous",
                        "amount": parse_amount(amt_obj.get("amount", 0)),
                        "currency": amt_obj.get("currency", currency),
                        "date": n.get("createdAt", ""),
                        "note": n.get("message", "")
                    })

    return {
        "platform": "Chuffed",
        "title": title,
        "beneficiary": title,
        "organizer": organizer,
        "raised": raised,
        "goal": goal,
        "currency": currency,
        "status": "فعالة",
        "donors": donors
    }

def scrape_whydonate(url: str):
    slug = url.rstrip("/").split("/")[-1].split("?")[0]
    session = requests.Session(impersonate="chrome124")
    
    title = slug
    raised, goal, currency, organizer = 0, 0, "EUR", "غير محدد"
    donors = []

    api_url = f"https://whydonate.com{slug}/"
    api_res = session.get(api_url, timeout=20)
    if api_res.status_code == 200:
        data = api_res.json().get("data", api_res.json())
        title = data.get("title", title)
        raised = parse_amount(data.get("amount_raised", 0))
        goal = parse_amount(data.get("target_amount", 0))
        currency = data.get("currency", "EUR")
        user_info = data.get("user", {})
        if isinstance(user_info, dict):
            organizer = f"{user_info.get('first_name', '')} {user_info.get('last_name', '')}".strip() or organizer

    page = 1
    while True:
        don_url = f"https://whydonate.com{slug}/donations/?page={page}&page_size=100"
        d_res = session.get(don_url, timeout=20)
        if d_res.status_code != 200:
            break
        d_json = d_res.json()
        results = d_json.get("results", d_json.get("data", []))
        if not results:
            break
        for d in results:
            donors.append({
                "name": d.get("name") or d.get("donor_name") or "Anonymous",
                "amount": parse_amount(d.get("amount", 0)),
                "currency": d.get("currency", currency),
                "date": d.get("created_at") or d.get("date", ""),
                "note": d.get("message", "")
            })
        if not d_json.get("next"):
            break
        page += 1

    return {
        "platform": "Whydonate",
        "title": title,
        "beneficiary": title,
        "organizer": organizer,
        "raised": raised,
        "goal": goal,
        "currency": currency,
        "status": "فعالة",
        "donors": donors
    }

@app.get("/")
def health_check():
    return {"status": "online", "message": "محرك سحب الحملات يعمل بنجاح"}

@app.post("/api/analyze")
def analyze_campaign(req: ScrapeRequest):
    url = normalize_url(req.url)
    try:
        if "gofundme.com" in url:
            result = scrape_gofundme(url)
        elif "chuffed.org" in url:
            result = scrape_chuffed(url)
        elif "whydonate.com" in url:
            result = scrape_whydonate(url)
        else:
            raise HTTPException(status_code=400, detail=f"الرابط غير مدعوم: {url}")

        donors = sorted(result["donors"], key=lambda x: x["amount"], reverse=True)
        result["donors"] = donors
        result["total_donors"] = len(donors)

        dates = [d["date"] for d in donors if d["date"]]
        result["last_donation_date"] = max(dates) if dates else "غير متوفر"
        result["progress_percent"] = round((result["raised"] / result["goal"]) * 100, 1) if result["goal"] > 0 else 0

        return result
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
