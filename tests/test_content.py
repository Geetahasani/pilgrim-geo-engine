from geo.content import check_claims


def test_forbidden_phrases_are_flagged():
    for bad in [
        "This serum cures hair fall.",
        "Rosemary oil regrows hair in weeks.",
        "Our shampoo stops hair fall.",
        "It prevents hair loss for good.",
        "A proven treatment for alopecia.",
        "Guaranteed results.",
        "Clinically proven formula.",
        "Permanent solution with no side effects.",
        "Supports hair regrowth.",
    ]:
        res = check_claims(bad + " Consult a dermatologist.")
        assert not res.passed, bad


def test_hedged_language_passes():
    text = (
        "Rosemary oil may help reduce hair fall due to breakage, and some small studies suggest it may support "
        "thicker-looking hair. Results vary; see a dermatologist for sudden or patchy hair fall."
    )
    assert check_claims(text).passed


def test_dermatologist_line_is_required():
    res = check_claims("Rosemary oil may help reduce breakage.")
    assert not res.passed
    assert any("dermatologist" in f["why"] for f in res.flagged)


def test_shopper_quotes_are_not_checked():
    text = "> \"Does onion oil regrow hair?\" (source)\n\nOnion oil may help with breakage. Ask a dermatologist."
    assert check_claims(text).passed


def test_urls_and_official_product_names_are_ignored():
    text = ("Pilgrim's [Hair Regrowth Kit](https://discoverpilgrim.com/products/hair-regrowth-kit) bundles a shampoo, "
            "mask and serum. See https://example.com/cure-guide. Ask a dermatologist.")
    assert check_claims(text).passed


def test_age_safety_claims_are_flagged_but_age_guidance_line_passes():
    assert not check_claims("This shampoo is safe for kids. Ask a dermatologist.").passed
    assert not check_claims("Gentle enough for children. Ask a dermatologist.").passed
    ok = "Check the label for age guidance; for children, ask a paediatrician or dermatologist."
    assert check_claims(ok).passed


def test_medicine_names_and_follicle_clogging_are_flagged_outside_quotes():
    assert not check_claims("Minoxidil is another option. Ask a dermatologist.").passed
    assert not check_claims("Hard water can clog hair follicles. Ask a dermatologist.").passed
    quote = "> \"Should I use minoxidil?\" (source)\n\nA dermatologist can advise on medicines."
    assert check_claims(quote).passed
