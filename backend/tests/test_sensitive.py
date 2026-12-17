from app.sensitive import clean_value, is_allowed, scrub_text


def test_disallowed_fields_never_pass():
    for f in ("phone", "home_address", "email", "family", "health", "salary"):
        assert not is_allowed(f, "anything")


def test_values_with_contact_details_are_dropped():
    assert clean_value("location_city", "123 Main Street, Denver") is None
    assert clean_value("employer", "call +1 (555) 123-4567") is None
    assert clean_value("alias", "sam@example.com") is None
    assert clean_value("location_city", "Denver, CO") == "Denver, CO"


def test_bio_drops_sensitive_sentences():
    bio = "Engineer and climber. Proud mother of two kids. Recovering from cancer. Email me at a@b.co"
    out = clean_value("bio", bio)
    assert out.startswith("Engineer and climber.")
    assert "mother" not in out and "cancer" not in out and "a@b.co" not in out


def test_scrub_text():
    t = scrub_text("Reach me at 555-123-4567 or x@y.com, 42 Elm Street")
    assert "555" not in t and "x@y.com" not in t and "Elm" not in t
