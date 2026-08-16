import pytest

from views.sales_window import SalesWindow


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("9", ["9"]),
        ("u9", ["u", "9"]),
        ("u 9", ["u", "9"]),
        ("urdu 9", ["urdu", "9"]),
        ("  ", []),
    ],
)
def test_tokenize_search_query_handles_single_char_digits_and_multi_tokens(query, expected):
    assert SalesWindow._tokenize_search_query(query) == expected


def test_product_search_requires_every_token_and_scores_relevance():
    products = [
        {"id": 1, "name": "Urdu 9 Notebook", "barcode": "U9001"},
        {"id": 2, "name": "Art Notebook", "barcode": "12345"},
        {"id": 3, "name": "Urdu Grammar Book", "barcode": "9999"},
    ]

    matches = []
    for product in products:
        is_match, score = SalesWindow._score_product_match(product, ["u", "9"])
        if is_match:
            matches.append((product["id"], score))

    assert [item_id for item_id, _ in matches] == [1, 3]
    assert matches[0][1] > 0

    ranked = SalesWindow._rank_search_results(products, ["u", "9"])
    assert [product["id"] for product in ranked] == [1, 3]

    ranked_single_digit = SalesWindow._rank_search_results(products, ["9"])
    assert [product["id"] for product in ranked_single_digit] == [1, 3]
