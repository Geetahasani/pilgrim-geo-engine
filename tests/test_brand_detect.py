from geo.brand_detect import detect, urls_named_in_text
from geo import config

BRANDS = config.brands()


def mentioned(text, verify=None):
    return {b for b, m in detect(text, BRANDS, verify).items() if m.mentioned}


def test_aliases_case_and_spacing():
    assert mentioned("Try mama earth onion shampoo or MAMAEARTH oil") == {"Mamaearth"}
    assert mentioned("Derma Co 3% Redensyl serum") == {"The Derma Co"}
    assert mentioned("The Derma Co. has a serum") == {"The Derma Co"}
    assert mentioned("WOW Skin Science onion oil") == {"WOW Skin Science"}
    assert mentioned("Pilgrim's Redensyl serum is popular") == {"Pilgrim"}


def test_word_boundaries():
    assert mentioned("pilgrimage to Kashi") == set()
    assert mentioned("Mamaearthly delights") == set()


def test_ambiguous_aliases_need_context():
    assert mentioned("Eat a plum every day for vitamins") == set()  # fruit
    assert mentioned("Wow, that is a lot of hair fall!") == set()  # interjection
    assert mentioned("Keep a minimalist routine with fewer products") == set()
    assert mentioned("Plum shampoo with green tea") == {"Plum"}
    assert mentioned("WOW onion oil is cheap") == {"WOW Skin Science"}
    assert mentioned("Minimalist 18% hair growth actives serum") == {"Minimalist"}


def test_llm_verifier_used_only_for_bare_ambiguous_hits():
    calls = []

    def verify(brand, snippet):
        calls.append(brand)
        return True

    assert "Plum" in mentioned("My favourites so far: Plum.", verify)
    assert calls == ["Plum"]
    calls.clear()
    mentioned("Plum shampoo is nice", verify)  # context word present: no LLM call
    assert calls == []


def test_position_order():
    res = detect("Mamaearth is cheaper than Pilgrim, and Plum Goodness too.", BRANDS)
    assert (res["Mamaearth"].position, res["Pilgrim"].position, res["Plum"].position) == (1, 2, 3)
    assert res["Minimalist"].position is None


def test_domain_counts_as_mention_and_url_extraction():
    assert "Pilgrim" in mentioned("See discoverpilgrim.com for details")
    urls = urls_named_in_text("Check https://www.mamaearth.in/product/x and nykaa.com, e.g. reviews.")
    assert [u["domain"] for u in urls] == ["mamaearth.in", "nykaa.com"]
