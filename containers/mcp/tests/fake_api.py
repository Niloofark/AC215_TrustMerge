"""Small deterministic API for the MCP card and scripted demo."""

from fastapi import FastAPI

app = FastAPI()

FIELDS = [
    {"field": "name", "value": "Air Canada", "quote": "Air Canada", "number": None},
    {"field": "founded", "value": "1937", "quote": "founded in 1937", "number": None},
    {"field": "country", "value": "Canada", "quote": "Canada's largest airline", "number": None},
    {"field": "city", "value": "Montreal", "quote": "headquartered in Montreal", "number": None},
    {"field": "industry", "value": "airline", "quote": "largest airline", "number": None},
    {
        "field": "assets",
        "value": "US$22.4 billion",
        "quote": "assets of US$22.4 billion",
        "number": "22400000000",
    },
    {
        "field": "revenue",
        "value": "US$16.1 billion",
        "quote": "revenue of US$16.1 billion",
        "number": "16100000000",
    },
]


@app.post("/api/extract")
def extract():
    return {"fields": FIELDS, "dropped": [], "model": "fake-air-canada", "suggested_id": "web-0123456789"}
