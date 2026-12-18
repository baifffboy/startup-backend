import pytest
from app.scoring import enrich, risk_level, CATEGORY_TITLES, RECOMMENDATIONS


@pytest.mark.parametrize("kind,conf,expected", [
    ("email_exposure", 0.95, "high"),
    ("contact", 0.95, "high"),
    ("contact", 0.4, "medium"),
    ("photo", 0.95, "medium"),
    ("profile", 0.45, "low"),
    ("profile", 0.9, "medium"),
    ("mention", 0.4, "low"),
    ("manual", 0.2, "low"),
    ("unknown", 0.9, "low"),
])
def test_risk_level(kind, conf, expected):
    assert risk_level(kind, conf) == expected


def test_enrich_adds_fields():
    item = enrich({"kind": "email_exposure", "confidence": 0.95})
    assert item["category"] == CATEGORY_TITLES["email_exposure"]
    assert item["risk"] == "high"
    assert item["recommendation"]["text"] == RECOMMENDATIONS["email_exposure"][0]


def test_enrich_unknown_kind_falls_back():
    item = enrich({"kind": "weird", "confidence": 0.5})
    assert item["category"] == "Другое"
    assert item["risk"] in {"low", "medium", "high"}
    assert item["recommendation"]["text"]
