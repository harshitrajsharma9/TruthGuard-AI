import os
import re
import requests
from flask import Flask, render_template, request, jsonify
from dotenv import load_dotenv
from urllib.parse import urlparse

load_dotenv()
app = Flask(__name__)
app.config["JSON_SORT_KEYS"] = False

TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "").strip()
GOOGLE_FACTCHECK_API_KEY = os.getenv("GOOGLE_FACTCHECK_API_KEY", "").strip()
TIMEOUT = 18

def clean_text(value, limit=4000):
    return re.sub(r"\s+", " ", (value or "").strip())[:limit]

def host_of(url):
    try:
        return urlparse(url).netloc.replace("www.", "")
    except Exception:
        return ""

def google_fact_checks(claim):
    if not GOOGLE_FACTCHECK_API_KEY:
        return []
    endpoint = "https://factchecktools.googleapis.com/v1alpha1/claims:search"
    try:
        response = requests.get(endpoint, params={
            "query": claim,
            "key": GOOGLE_FACTCHECK_API_KEY,
            "languageCode": "en",
            "pageSize": 8
        }, timeout=TIMEOUT)
        response.raise_for_status()
        data = response.json()
        results = []
        for item in data.get("claims", []):
            for review in item.get("claimReview", []):
                results.append({
                    "claim": item.get("text", ""),
                    "publisher": review.get("publisher", {}).get("name", "Fact-check publisher"),
                    "title": review.get("title", "Fact-check"),
                    "rating": review.get("textualRating", "Rating not provided"),
                    "url": review.get("url", ""),
                    "date": review.get("reviewDate", "")
                })
        return results
    except requests.RequestException:
        return []

def web_search(claim):
    if not TAVILY_API_KEY:
        return []
    try:
        response = requests.post(
            "https://api.tavily.com/search",
            json={
                "api_key": TAVILY_API_KEY,
                "query": claim,
                "search_depth": "advanced",
                "topic": "news",
                "max_results": 8,
                "include_answer": False
            },
            timeout=TIMEOUT
        )
        response.raise_for_status()
        data = response.json()
        return [{
            "title": item.get("title", "Untitled source"),
            "url": item.get("url", ""),
            "domain": host_of(item.get("url", "")),
            "snippet": item.get("content", ""),
            "published_date": item.get("published_date") or ""
        } for item in data.get("results", [])]
    except requests.RequestException:
        return []

def assess(fact_checks, sources):
    # Ratings are not silently treated as ground truth: display publisher ratings
    # and use conservative labels only when multiple independent signals exist.
    ratings = " ".join(x.get("rating", "").lower() for x in fact_checks)
    false_terms = ("false", "pants on fire", "fake", "incorrect", "misleading")
    true_terms = ("true", "correct", "accurate")
    false_hits = sum(any(term in x.get("rating", "").lower() for term in false_terms) for x in fact_checks)
    true_hits = sum(any(term in x.get("rating", "").lower() for term in true_terms) for x in fact_checks)

    unique_publishers = {x.get("publisher", "").lower() for x in fact_checks if x.get("publisher")}
    if fact_checks and false_hits >= 2 and len(unique_publishers) >= 2:
        return "Likely false", "high", "Multiple fact-check reviews from different publishers rate related claims as false or misleading. Read each review to confirm it addresses the same wording and context."
    if fact_checks and true_hits >= 2 and len(unique_publishers) >= 2:
        return "Supported by fact-checks", "high", "Multiple fact-check reviews from different publishers rate related claims as true or accurate. Check dates and context before sharing."
    if fact_checks:
        return "Previously fact-checked — review context", "medium", "Related fact-checks were found, but their ratings may differ or may refer to a differently worded claim. Open the reviews before deciding."
    if sources:
        return "Unverified — evidence found", "low", "Search results were found, but this tool did not find a matching fact-check review. Search results alone do not prove a claim true or false."
    return "Insufficient evidence", "low", "No matching fact-check reviews or searchable evidence were returned. This is not proof that the claim is false."

@app.get("/")
def home():
    return render_template("index.html")

@app.post("/api/check")
def check_claim():
    payload = request.get_json(silent=True) or {}
    claim = clean_text(payload.get("claim"))
    if len(claim) < 12:
        return jsonify({"error": "Enter a claim with at least 12 characters."}), 400
    fact_checks = google_fact_checks(claim)
    sources = web_search(claim)
    verdict, confidence, explanation = assess(fact_checks, sources)
    return jsonify({
        "claim": claim,
        "verdict": verdict,
        "confidence": confidence,
        "explanation": explanation,
        "fact_checks": fact_checks,
        "sources": sources,
        "coverage": {
            "google_fact_check_api": bool(GOOGLE_FACTCHECK_API_KEY),
            "live_web_search": bool(TAVILY_API_KEY)
        },
        "disclaimer": "Automated research aid, not a definitive determination. Verify the exact wording, date, location, original documents and source credibility. Do not treat absence of results as evidence of falsity."
    })

@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "fact_check_api_configured": bool(GOOGLE_FACTCHECK_API_KEY),
                    "web_search_configured": bool(TAVILY_API_KEY)})

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.getenv("PORT", "5000")), debug=True)
