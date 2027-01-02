from cleansweep.analysis import find_duplicates
from cleansweep.analysis.minhash import body_text


def test_finds_exact_and_near_duplicates(toy_repo):
    pairs = {frozenset((a.key, b.key)): s for a, b, s in find_duplicates(toy_repo)}
    exact = frozenset(("shopcart/discounts.py::_round_price", "shopcart/utils.py::round_price"))
    near = frozenset(("shopcart/storage.py::_safe_round", "shopcart/utils.py::round_price"))
    assert pairs[exact] == 1.0
    assert 0.8 <= pairs[near] < 1.0


def test_body_text_ignores_docstring(toy_repo):
    from cleansweep.core.models import CodeUnit

    text = body_text(toy_repo, CodeUnit("shopcart/utils.py", "function", "round_price"))
    assert text.startswith("if value is None")


def test_the_indexed_search_finds_every_pair(toy_repo):
    import itertools

    from cleansweep.analysis.minhash import _functions, _normalized_tokens, _shingles

    sets = [(u.key, _shingles(_normalized_tokens(src))) for u, src in _functions(toy_repo)]
    for threshold in (0.3, 0.5, 0.8, 1.0):
        want = {
            frozenset((a, b))
            for (a, sa), (b, sb) in itertools.combinations(sets, 2)
            if sa and sb and len(sa & sb) / len(sa | sb) >= threshold
        }
        got = {frozenset((a.key, b.key)) for a, b, _ in find_duplicates(toy_repo, threshold)}
        assert got == want
